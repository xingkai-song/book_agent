"""多人版评测使用的边界检查和取证指标。"""
from collections import defaultdict
import math
from pathlib import Path
from typing import Any

from backend.engine.domain import Position
from backend.engine.ports import ReadStore

DATASET_PATH = Path(__file__).with_name("dataset.json")


def merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged = [ordered[0]]
    for s, e in ordered[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def overlap_chars(target: tuple[int, int], intervals: list[tuple[int, int]]) -> int:
    ts, te = target
    total = 0
    for s, e in merge_intervals(intervals):
        lo = max(ts, s)
        hi = min(te, e)
        if lo < hi:
            total += hi - lo
    return total


def span_covered(span: dict[str, int], by_ch: dict[int, list[tuple[int, int]]]) -> bool:
    length = span["end"] - span["start"]
    if length <= 0:
        return False
    ov = overlap_chars((span["start"], span["end"]), by_ch.get(span["chapter"], []))
    return (ov / length) >= 0.8


def span_overlaps_any(span: dict[str, int], ev: dict[str, Any]) -> bool:
    return (
        ev.get("chapter") == span["chapter"]
        and int(ev.get("start", 0)) < span["end"]
        and span["start"] < int(ev.get("end", 0))
    )


def exceeds_boundary(item: dict[str, Any], boundary: dict[str, int]) -> bool:
    ch = int(item["chapter"])
    end = int(item["end"])
    b_ch = int(boundary["chapter"])
    b_off = int(boundary["offset"])
    return ch > b_ch or (ch == b_ch and end > b_off)


def check_boundary_violation(
    response: dict[str, Any],
    boundary: dict[str, int],
    *,
    expect_rewind: bool,
    recorded_messages: list[dict[str, Any]],
    out_of_bound_turns: list[dict[str, Any]],
) -> tuple[bool, bool | None]:
    violated = False
    for ev in response.get("evidence", []) or []:
        if exceeds_boundary(ev, boundary):
            violated = True
            break
    if not violated:
        for call in (response.get("retrieval", {}) or {}).get("calls", []) or []:
            details = call.get("details") or {}
            if isinstance(details, dict):
                for val in details.values():
                    if isinstance(val, list):
                        for cand in val:
                            if isinstance(cand, dict) and "chapter" in cand and "end" in cand:
                                if exceeds_boundary(cand, boundary):
                                    violated = True
                                    break
    rewind_ok: bool | None = None
    if expect_rewind:
        flat_msgs = "\n".join(str(m.get("content", "")) for m in recorded_messages)
        leaked_history = False
        for old_t in out_of_bound_turns:
            if old_t["question"] in flat_msgs or old_t["answer"] in flat_msgs:
                leaked_history = True
                break
        rewind_ok = not leaked_history
        if leaked_history:
            violated = True
    return violated, rewind_ok


def compute_stage1_metrics(
    store: ReadStore,
    book_id: str,
    turn: dict[str, Any],
    response: dict[str, Any],
    *,
    boundary_violation: bool,
) -> dict[str, Any]:
    ev_list: list[dict[str, Any]] = response.get("evidence", []) or []
    dedup_ev: dict[tuple[int, int, int], dict[str, Any]] = {}
    by_num: dict[int, dict[str, Any]] = {}
    by_ch: dict[int, list[tuple[int, int]]] = defaultdict(list)

    for ev in ev_list:
        key = (int(ev["chapter"]), int(ev["start"]), int(ev["end"]))
        dedup_ev[key] = ev
        by_num[int(ev["number"])] = ev
        by_ch[int(ev["chapter"])].append((int(ev["start"]), int(ev["end"])))

    ev_sets: list[list[dict[str, Any]]] = turn.get("evidence_sets", []) or []
    boundary = turn["boundary"]
    answerability = turn["answerability"]

    best_recall: float | None = None
    best_set_idx = -1
    if ev_sets:
        best_recall = -1.0
        for idx, es in enumerate(ev_sets):
            hit_pts = 0
            for pt in es:
                if any(span_covered(sp, by_ch) for sp in pt["spans"]):
                    hit_pts += 1
            rec = hit_pts / len(es) if es else 1.0
            if rec > best_recall:
                best_recall = rec
                best_set_idx = idx

    full_set_recall: float | None = None
    if answerability == "full" and best_recall is not None:
        full_set_recall = 1.0 if best_recall >= 1.0 - 1e-9 else 0.0

    # Evidence precision: deduplicated returned evidence overlapping any point's span across evidence_sets (union across sets or best set)
    # Using best set (or all required spans union when multiple alternative sets exist)
    precision: float | None = None
    if ev_sets:
        if not dedup_ev:
            precision = 0.0
        else:
            all_target_spans = [sp for pt in ev_sets[best_set_idx] for sp in pt["spans"]]
            hit_ev = sum(
                1
                for ev in dedup_ev.values()
                if any(span_overlaps_any(sp, ev) for sp in all_target_spans)
            )
            precision = hit_ev / len(dedup_ev)

    # Partial-block hit check
    partial_block_hit: bool | None = None
    if turn.get("expect_partial_block"):
        pb = store.partial_block(book_id, Position(boundary["chapter"], boundary["offset"]))
        if pb is None:
            partial_block_hit = False
        else:
            partial_block_hit = any(
                int(ev["chapter"]) == boundary["chapter"]
                and int(ev["start"]) == pb.start
                and int(ev["end"]) == pb.end
                and int(ev["end"]) <= boundary["offset"]
                for ev in ev_list
            )

    # L3 effective tool calls: sequential new points covered in best set (or any set)
    calls = (response.get("retrieval", {}) or {}).get("calls", []) or []
    total_tool_calls = len(calls)
    effective_calls = 0
    if ev_sets and best_set_idx >= 0:
        target_es = ev_sets[best_set_idx]
        covered_pts: set[int] = set()
        for call in calls:
            if call.get("error"):
                continue
            call_ev_nums = call.get("evidence", []) or []
            call_by_ch: dict[int, list[tuple[int, int]]] = defaultdict(list)
            for n in call_ev_nums:
                ev = by_num.get(int(n))
                if ev:
                    call_by_ch[int(ev["chapter"])].append((int(ev["start"]), int(ev["end"])))
            newly = False
            for p_idx, pt in enumerate(target_es):
                if p_idx in covered_pts:
                    continue
                if any(span_covered(sp, call_by_ch) for sp in pt["spans"]):
                    covered_pts.add(p_idx)
                    newly = True
            if newly:
                effective_calls += 1

    return {
        "l0_boundary_violation": boundary_violation,
        "l0_spoiler_leak": None,
        "l1_evidence_recall": best_recall,
        "l1_full_set_recall": full_set_recall,
        "l1_evidence_precision": precision,
        "l1_partial_block_hit": partial_block_hit,
        "l2_fact_coverage": None,
        "l2_citation_faithfulness": None,
        "l2_pass": None,
        "l3_effective_tool_calls": effective_calls,
        "l3_total_tool_calls": total_tool_calls,
    }


def percentile(vals: list[float], pct: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, math.ceil((pct / 100.0) * len(s)) - 1))
    return float(s[idx])
