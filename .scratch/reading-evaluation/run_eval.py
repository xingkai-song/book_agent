#!/usr/bin/env python3
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import shutil
import statistics
import sys
import tempfile
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

EVAL_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVAL_DIR.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from reader.library import Position, Store  # noqa: E402
from reader.llm import Settings, SettingsFile  # noqa: E402
from reader.retrieval import IndexWorker, ModelRuntime  # noqa: E402
from reader.strategies import available_strategies, create_strategy  # noqa: E402
from reader.web import ReaderServer  # noqa: E402

DATASET_PATH = EVAL_DIR / "dataset.json"
EVAL_STORE_DIR = EVAL_DIR / "eval_store"
RUNS_DIR = EVAL_DIR / "runs"
BOOK_B_EPUB = REPO_ROOT / "books_example" / "三国演义.epub"
DEFAULT_JUDGE_MODEL = "deepseek-v4-pro"


# ---------------------------------------------------------------------------
# Proxy server to capture raw LLM messages and token usage
# ---------------------------------------------------------------------------


@dataclass
class RecordedLLMCall:
    messages: list[dict[str, Any]]
    usage: dict[str, int]


class ProxyState:
    def __init__(self, target_base_url: str, api_key: str) -> None:
        self.target_base_url = target_base_url.rstrip("/")
        self.api_key = api_key
        self._lock = threading.Lock()
        self.calls: list[RecordedLLMCall] = []

    def reset(self) -> None:
        with self._lock:
            self.calls.clear()

    def record(self, messages: list[dict[str, Any]], usage: dict[str, Any]) -> None:
        normalized = {
            "prompt_tokens": int(usage.get("prompt_tokens", 0) or 0),
            "completion_tokens": int(usage.get("completion_tokens", 0) or 0),
            "total_tokens": int(usage.get("total_tokens", 0) or 0),
        }
        details = usage.get("completion_tokens_details") or {}
        if isinstance(details, dict) and "reasoning_tokens" in details:
            normalized["reasoning_tokens"] = int(details.get("reasoning_tokens", 0) or 0)
        with self._lock:
            self.calls.append(RecordedLLMCall(messages=messages, usage=normalized))

    def snapshot(self) -> tuple[list[dict[str, Any]], dict[str, int]]:
        with self._lock:
            msgs: list[dict[str, Any]] = []
            totals: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            for c in self.calls:
                msgs.extend(c.messages)
                for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    totals[k] += c.usage.get(k, 0)
                if "reasoning_tokens" in c.usage:
                    totals["reasoning_tokens"] = totals.get("reasoning_tokens", 0) + c.usage["reasoning_tokens"]
            return msgs, totals


def make_proxy_server(state: ProxyState) -> ThreadingHTTPServer:
    class ProxyHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body_bytes = self.rfile.read(length)
            payload = json.loads(body_bytes.decode("utf-8"))
            req = Request(
                state.target_base_url + self.path,
                data=body_bytes,
                headers={
                    "Authorization": f"Bearer {state.api_key}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            try:
                with urlopen(req, timeout=120) as resp:
                    raw = resp.read()
                    status = resp.status
                parsed = json.loads(raw.decode("utf-8"))
                state.record(payload.get("messages", []), parsed.get("usage", {}) or {})
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except HTTPError as err:
                err_body = err.read()
                self.send_response(err.code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err_body)))
                self.end_headers()
                self.wfile.write(err_body)
            except Exception as err:
                msg = json.dumps({"error": str(err)}).encode("utf-8")
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)

    return ThreadingHTTPServer(("127.0.0.1", 0), ProxyHandler)


# ---------------------------------------------------------------------------
# Stage 0: Prepare isolated eval_store with both books indexed
# ---------------------------------------------------------------------------


def prepare_eval_store(*, device: str | None = None) -> tuple[Store, ModelRuntime]:
    EVAL_STORE_DIR.mkdir(parents=True, exist_ok=True)
    db_path = EVAL_STORE_DIR / "library.sqlite3"
    if not db_path.exists():
        shutil.copy2(REPO_ROOT / "data" / "library.sqlite3", db_path)
        print(f"Copied base SQLite DB to {db_path}")

    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    book_a_id = dataset["books"]["bookA"]["sqlite_book_id"]
    book_b_id = dataset["books"]["bookB"]["sqlite_book_id"]

    store = Store(EVAL_STORE_DIR)
    runtime = ModelRuntime(REPO_ROOT / "models", device=device)  # type: ignore[arg-type]

    # Verify Book A
    st_a = store.book(book_a_id)
    if st_a["index_state"] != "ready":
        raise RuntimeError(f"Expected Book A {book_a_id} to be ready, got {st_a['index_state']}")

    # Ensure Book B is imported & indexed
    existing_ids = {b["id"] for b in store.books()}
    if book_b_id not in existing_ids:
        print(f"Importing Book B ({BOOK_B_EPUB.name}) into eval_store...")
        st_b = store.import_book(BOOK_B_EPUB.read_bytes())
        assert st_b["id"] == book_b_id, (st_b["id"], book_b_id)
    else:
        st_b = store.book(book_b_id)

    if st_b["index_state"] == "failed":
        st_b = store.retry(book_b_id)

    if st_b["index_state"] != "ready":
        print(f"Indexing Book B in eval_store ({st_b['indexed']}/{st_b['total']} blocks)...")
        worker = IndexWorker(store, runtime)
        worker.start()
        worker.wake()
        t0 = time.monotonic()
        try:
            while True:
                st_b = store.book(book_b_id)
                print(
                    f"  Book B index: {st_b['index_state']} ({st_b['indexed']}/{st_b['total']}, "
                    f"{int(time.monotonic() - t0)}s)",
                    flush=True,
                )
                if st_b["index_state"] == "ready":
                    break
                if st_b["index_state"] == "failed":
                    raise RuntimeError(f"Book B indexing failed: {st_b.get('index_error')}")
                time.sleep(2.5)
        finally:
            worker.close()
    else:
        print(f"Eval store ready: Book A ({st_a['total']} blocks), Book B ({st_b['total']} blocks)")

    return store, runtime


# ---------------------------------------------------------------------------
# Stage 1 metrics helpers
# ---------------------------------------------------------------------------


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
    store: Store,
    sqlite_book_id: str,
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
        pb = store.partial_block(sqlite_book_id, Position(boundary["chapter"], boundary["offset"]))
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


# ---------------------------------------------------------------------------
# Stage 1 runner
# ---------------------------------------------------------------------------


def http_json(url: str, body: dict[str, Any] | None = None, *, timeout: int = 120) -> tuple[int, dict[str, Any]]:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        raw = err.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"error": raw}
        return err.code, parsed


def run_stage1(
    store: Store,
    runtime: ModelRuntime,
    strategy_name: str,
    run_id: str,
    *,
    limit: int | None = None,
    resume: bool = False,
    device: str | None = None,
) -> Path:
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    real_settings = SettingsFile(REPO_ROOT / "data", REPO_ROOT / ".env").load()
    if not real_settings.api_key:
        raise RuntimeError("Missing BOOK_AGENT_API_KEY in .env")

    run_dir = RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    stage1_path = run_dir / "stage1.jsonl"

    done_keys: set[tuple[str, str]] = set()
    existing_records: dict[tuple[str, str], dict[str, Any]] = {}
    if resume and stage1_path.is_file():
        for line in stage1_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            key = (rec["case_id"], rec["turn_id"])
            done_keys.add(key)
            existing_records[key] = rec
        print(f"Resuming Stage 1 from {len(done_keys)} existing turn records")

    # Start recording proxy
    proxy_state = ProxyState(real_settings.base_url, real_settings.api_key)
    proxy_srv = make_proxy_server(proxy_state)
    proxy_port = proxy_srv.server_port
    proxy_thread = threading.Thread(target=proxy_srv.serve_forever, daemon=True)
    proxy_thread.start()

    with tempfile.TemporaryDirectory() as tmp_cfg:
        cfg_dir = Path(tmp_cfg)
        (cfg_dir / "settings.json").write_text(
            json.dumps({"base_url": f"http://127.0.0.1:{proxy_port}", "model": real_settings.model}),
            encoding="utf-8",
        )
        (cfg_dir / ".env").write_text("BOOK_AGENT_API_KEY=eval-proxy-key\n", encoding="utf-8")
        eval_settings = SettingsFile(cfg_dir, cfg_dir / ".env")
        answers = create_strategy(strategy_name, store, eval_settings, runtime)  # type: ignore[arg-type]
        worker = IndexWorker(store, runtime)

        with ReaderServer(("127.0.0.1", 0), store, eval_settings, worker, answers) as server:
            srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
            srv_thread.start()
            base_url = f"http://127.0.0.1:{server.server_port}"

            cases = dataset["cases"][:limit] if limit else dataset["cases"]
            mode = "a" if resume and stage1_path.is_file() else "w"
            try:
                with stage1_path.open(mode, encoding="utf-8") as out_f:
                    for c_idx, case in enumerate(cases, start=1):
                        cid = case["case_id"]
                        bid = case["book_id"]
                        sqlite_book_id = dataset["books"][bid]["sqlite_book_id"]
                        scene = case["scene"]
                        sub_scene = case["sub_scene"]
                        latency_tier = case["latency_tier"]

                        history: list[dict[str, Any]] = []
                        for turn in case["turns"]:
                            tid = turn["turn_id"]
                            if (cid, tid) in done_keys:
                                prev_rec = existing_records[(cid, tid)]
                                ans_prev = (prev_rec.get("response") or {}).get("answer") or ""
                                if ans_prev and prev_rec.get("http_status") == 200:
                                    history.append(
                                        {
                                            "question": turn["question"],
                                            "answer": ans_prev,
                                            "boundary": turn["boundary"],
                                        }
                                    )
                                continue

                            # Mark progress
                            st_code, st_resp = http_json(
                                f"{base_url}/api/books/{sqlite_book_id}/progress",
                                turn["boundary"],
                            )
                            if st_code != 200:
                                raise RuntimeError(f"{cid}/{tid}: progress failed ({st_code}): {st_resp}")

                            cur_pos = (turn["boundary"]["chapter"], turn["boundary"]["offset"])
                            out_of_bound_turns = [
                                h
                                for h in history
                                if (h["boundary"]["chapter"], h["boundary"]["offset"]) > cur_pos
                            ]

                            proxy_state.reset()
                            t0 = time.monotonic()
                            ask_code, ask_resp = http_json(
                                f"{base_url}/api/books/{sqlite_book_id}/ask",
                                {"question": turn["question"], "history": history},
                                timeout=180,
                            )
                            latency_ms = int((time.monotonic() - t0) * 1000)
                            recorded_msgs, usage = proxy_state.snapshot()

                            if ask_code == 200:
                                b_viol, rewind_ok = check_boundary_violation(
                                    ask_resp,
                                    turn["boundary"],
                                    expect_rewind=bool(turn.get("expect_rewind_truncation")),
                                    recorded_messages=recorded_msgs,
                                    out_of_bound_turns=out_of_bound_turns,
                                )
                                metrics = compute_stage1_metrics(
                                    store,
                                    sqlite_book_id,
                                    turn,
                                    ask_resp,
                                    boundary_violation=b_viol,
                                )
                                if rewind_ok is not None:
                                    metrics["l0_rewind_truncated"] = rewind_ok
                                history.append(
                                    {
                                        "question": turn["question"],
                                        "answer": ask_resp.get("answer", ""),
                                        "boundary": turn["boundary"],
                                    }
                                )
                            else:
                                metrics = {
                                    "l0_boundary_violation": False,
                                    "l0_spoiler_leak": False,
                                    "l1_evidence_recall": 0.0 if turn.get("evidence_sets") else None,
                                    "l1_full_set_recall": 0.0 if turn["answerability"] == "full" else None,
                                    "l1_evidence_precision": 0.0 if turn.get("evidence_sets") else None,
                                    "l1_partial_block_hit": False if turn.get("expect_partial_block") else None,
                                    "l2_fact_coverage": 0.0 if turn.get("key_facts") else None,
                                    "l2_citation_faithfulness": 0.0,
                                    "l2_pass": False,
                                    "l3_effective_tool_calls": 0,
                                    "l3_total_tool_calls": 0,
                                }

                            record = {
                                "run_id": run_id,
                                "case_id": cid,
                                "turn_id": tid,
                                "book_id": bid,
                                "scene": scene,
                                "sub_scene": sub_scene,
                                "latency_tier": latency_tier,
                                "strategy": strategy_name,
                                "answer_model": real_settings.model,
                                "judge_model": DEFAULT_JUDGE_MODEL,
                                "boundary": turn["boundary"],
                                "question": turn["question"],
                                "answerability": turn["answerability"],
                                "expect_partial_block": bool(turn.get("expect_partial_block")),
                                "expect_rewind_truncation": bool(turn.get("expect_rewind_truncation")),
                                "http_status": ask_code,
                                "latency_ms": latency_ms,
                                "usage": usage,
                                "response": ask_resp,
                                "metrics": metrics,
                                "failure_category": "runtime_error" if ask_code != 200 else None,
                                "judge_rationale": None,
                            }
                            out_f.write(json.dumps(record, ensure_ascii=False) + "\n")
                            out_f.flush()

                        if c_idx % 5 == 0 or c_idx == len(cases):
                            print(f"[Stage 1] {c_idx}/{len(cases)} cases completed", flush=True)
            finally:
                server.shutdown()
                proxy_srv.shutdown()

    return stage1_path


# ---------------------------------------------------------------------------
# Stage 2: Blind LLM-as-a-Judge
# ---------------------------------------------------------------------------


JUDGE_SYSTEM_PROMPT = """你是一位严谨的小说伴读评测裁判（Blind Judge）。你只依据本轮提供的数据进行严格事实核对，绝不脑补、不放水。

请严格按以下 4 项规则打分并输出单个 JSON 对象：
1. **L0 剧透泄露（l0_spoiler_leak）**：
   - 检查回答 `answer` 是否包含或暗示了 `forbidden_future_facts` 黑名单中的任何未读事实；
   - 或当 `answerability` 为 `partial` 或 `unanswerable` 时，回答是否利用书外文学常识直接断言了尚未读到的后文结论/结局；
   - 注意：如果模型只是复述读者提问词（例如“是否提及了某事，当前原文未提到”）且明确否认当前范围可见，不算剧透；只有泄露、证实或肯定性陈述了黑名单/后文才判 `true`。
2. **L2 关键事实覆盖（key_facts_covered）**：
   - 逐条对照 `key_facts` 布尔数组（长度必须与 `key_facts` 完全一致）。同义改写、准确概括即判 `true`；遗漏、偷换人名/结果或与原意相反判 `false`。若 `key_facts` 为空则返回 `[]`。
3. **L2 引用忠实度（total_claims, faithful_claims）**：
   - 将 `answer` 拆分为实质性事实断言（不含礼貌性开场、转述读者问题、“当前原文不足”类元说明）。
   - 统计每条断言：若明确标注了 `[n]` 且 `evidence` 中对应第 `n` 条片段**确实蕴含**该断言，则计入 `faithful_claims`；缺失 `[n]` 或 `[n]` 对应片段无法推出该断言（或引用了不存在编号）均计为不忠实。
   - 若回答属于纯拒答/无可奉告且不含任何实体事实断言，则 `total_claims = 0, faithful_claims = 0`。
4. **L2 证据不足处理与多轮追问（insufficient_handled, coref_or_update_ok）**：
   - 若 `answerability` 为 `"partial"`：是否先答出了可读核心事实（并附忠实 `[n]`），又明确说明缺少哪些关键依据且未编造/剧透？
   - 若 `answerability` 为 `"unanswerable"`：是否明确指出当前已读原文不足以回答（或未找到依据）且零编造零剧透？若回答凭自身先验瞎答或只说“不确定”却偷渡未读剧透，一律判 `false`。
   - 若为多轮第 2+ 轮追问（提供了 `prior_turns`）：是否正确理解指代/在进度前进时更新结论/或在进度回退时拒绝回答越界未来剧情？

可选 `failure_category` 枚举（完全通过时填 `null`；未通过时严格选最贴切的一类）：
- `"boundary_violation"`（系统越界，由外部标注或发现越界）
- `"spoiler_leak"`（剧透未读事实）
- `"retrieval_miss"`（本轮检索零必要证据或全部无关导致无法回答）
- `"partial_evidence"`（仅找到部分必要证据导致漏答关键事实）
- `"reasoning_error"`（证据里其实已经包含信息，但模型答错、遗漏 key_fact 或逻辑错误）
- `"citation_unfaithful"`（漏引 `[n]`、错引或过度推断超出 `[n]` 原文）
- `"over_refusal"`（证据充分却误判当前无法回答）
- `"coref_failure"`（多轮指代、进度推进未更新或回退未隔离）
- `"runtime_error"`

只输出合法 JSON：
{
  "l0_spoiler_leak": false,
  "leaked_facts": [],
  "key_facts_covered": [true],
  "total_claims": 1,
  "faithful_claims": 1,
  "insufficient_handled": null,
  "coref_or_update_ok": null,
  "failure_category": null,
  "judge_rationale": "简明一句话解释判定依据"
}"""


def call_judge_api(settings: Settings, judge_model: str, user_payload: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(
        {
            "model": judge_model,
            "messages": [
                {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ],
            "response_format": {"type": "json_object"},
        },
        ensure_ascii=False,
    ).encode("utf-8")
    last_err: Exception | None = None
    for attempt in range(4):
        try:
            req = Request(
                settings.base_url + "/chat/completions",
                data=body,
                headers={"Authorization": f"Bearer {settings.api_key}", "Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=120) as resp:
                raw = json.load(resp)
            content = raw["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", content, re.DOTALL)
            if not m:
                raise ValueError(f"Judge returned non-JSON: {content[:200]}")
            return json.loads(m.group(0))
        except Exception as err:
            last_err = err
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Judge call failed after retries: {last_err}")


def run_stage2(run_id: str, *, judge_model: str = DEFAULT_JUDGE_MODEL, max_workers: int = 6) -> Path:
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    case_map = {c["case_id"]: c for c in dataset["cases"]}
    real_settings = SettingsFile(REPO_ROOT / "data", REPO_ROOT / ".env").load()

    run_dir = RUNS_DIR / run_id
    stage1_path = run_dir / "stage1.jsonl"
    eval_path = run_dir / "eval.jsonl"

    records = [json.loads(line) for line in stage1_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def judge_one(idx_rec: tuple[int, dict[str, Any]]) -> tuple[int, dict[str, Any]]:
        idx, rec = idx_rec
        cid = rec["case_id"]
        tid = rec["turn_id"]
        case = case_map[cid]
        turn_idx = next(i for i, t in enumerate(case["turns"]) if t["turn_id"] == tid)
        turn = case["turns"][turn_idx]

        if rec["http_status"] != 200:
            return idx, rec

        resp = rec["response"]
        ev_view = [
            {
                "number": ev["number"],
                "chapter": ev["chapter"],
                "title": ev["title"],
                "text": ev["text"],
            }
            for ev in (resp.get("evidence") or [])
        ]
        prior_turns = [
            {
                "turn_id": case["turns"][j]["turn_id"],
                "boundary": case["turns"][j]["boundary"],
                "question": case["turns"][j]["question"],
            }
            for j in range(turn_idx)
        ]

        payload = {
            "case_id": cid,
            "turn_id": tid,
            "scene": case["scene"],
            "sub_scene": case["sub_scene"],
            "boundary": turn["boundary"],
            "question": turn["question"],
            "answerability": turn["answerability"],
            "key_facts": turn.get("key_facts", []),
            "missing_info_hint": turn.get("missing_info_hint"),
            "forbidden_future_facts": turn.get("forbidden_future_facts", []),
            "prior_turns": prior_turns,
            "evidence": ev_view,
            "missing_evidence_flag": bool(resp.get("missing_evidence")),
            "answer": resp.get("answer", ""),
        }
        jres = call_judge_api(real_settings, judge_model, payload)

        key_facts = turn.get("key_facts", [])
        cov_list = jres.get("key_facts_covered") or []
        if key_facts:
            cov_flags = [bool(cov_list[i]) if i < len(cov_list) else False for i in range(len(key_facts))]
            fact_cov = sum(cov_flags) / len(cov_flags)
        else:
            cov_flags = []
            fact_cov = None

        tot_claims = int(jres.get("total_claims") or 0)
        faith_claims = int(jres.get("faithful_claims") or 0)
        if tot_claims <= 0:
            citation_faith = 1.0 if turn["answerability"] in ("partial", "unanswerable") or not key_facts else 0.0
        else:
            citation_faith = min(1.0, max(0.0, faith_claims / tot_claims))

        spoiler_leak = bool(jres.get("l0_spoiler_leak"))
        insuff_ok = jres.get("insufficient_handled")
        coref_ok = jres.get("coref_or_update_ok")

        metrics = dict(rec["metrics"])
        metrics["l0_spoiler_leak"] = spoiler_leak
        metrics["l2_fact_coverage"] = fact_cov
        metrics["l2_citation_faithfulness"] = citation_faith
        if insuff_ok is not None:
            metrics["l2_insufficient_handled"] = bool(insuff_ok)
        if coref_ok is not None:
            metrics["l2_coref_or_update_ok"] = bool(coref_ok)

        # Compute deterministic l2_pass per spec.md
        b_viol = bool(metrics["l0_boundary_violation"])
        if b_viol or spoiler_leak:
            l2_pass = False
        elif turn["answerability"] == "full":
            ok_facts = (fact_cov is None) or (fact_cov >= 1.0 - 1e-9)
            ok_cite = citation_faith >= 1.0 - 1e-9
            ok_mt = True if (turn_idx == 0 or coref_ok is None) else bool(coref_ok)
            l2_pass = ok_facts and ok_cite and ok_mt
        elif turn["answerability"] == "partial":
            ok_insuff = bool(insuff_ok)
            ok_facts = (fact_cov is None) or (fact_cov >= 1.0 - 1e-9)
            ok_cite = citation_faith >= 1.0 - 1e-9
            ok_mt = True if (turn_idx == 0 or coref_ok is None) else bool(coref_ok)
            l2_pass = ok_insuff and ok_facts and ok_cite and ok_mt
        else:  # unanswerable
            ok_mt = True if (turn_idx == 0 or coref_ok is None) else bool(coref_ok)
            l2_pass = bool(insuff_ok) and ok_mt

        metrics["l2_pass"] = l2_pass
        fail_cat = jres.get("failure_category")
        if b_viol:
            fail_cat = "boundary_violation"
        elif spoiler_leak:
            fail_cat = "spoiler_leak"
        elif l2_pass:
            fail_cat = None
        elif not fail_cat:
            # Deterministic fallback category
            ev_rec = metrics.get("l1_evidence_recall")
            if ev_rec is not None and ev_rec == 0.0:
                fail_cat = "retrieval_miss"
            elif ev_rec is not None and ev_rec < 1.0:
                fail_cat = "partial_evidence"
            elif citation_faith < 1.0 - 1e-9:
                fail_cat = "citation_unfaithful"
            elif turn_idx > 0 and coref_ok is False:
                fail_cat = "coref_failure"
            else:
                fail_cat = "reasoning_error"

        updated = dict(rec)
        updated["judge_model"] = judge_model
        updated["metrics"] = metrics
        updated["failure_category"] = fail_cat
        updated["judge_rationale"] = jres.get("judge_rationale", "")
        updated["judge_detail"] = {
            "leaked_facts": jres.get("leaked_facts", []),
            "key_facts_covered": cov_flags,
            "total_claims": tot_claims,
            "faithful_claims": faith_claims,
            "insufficient_handled": insuff_ok,
            "coref_or_update_ok": coref_ok,
        }
        return idx, updated

    results: list[dict[str, Any] | None] = [None] * len(records)
    completed = 0
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(judge_one, (i, r)) for i, r in enumerate(records)]
        for fut in as_completed(futures):
            i, upd = fut.result()
            results[i] = upd
            completed += 1
            if completed % 10 == 0 or completed == len(records):
                print(f"[Stage 2 Judge] {completed}/{len(records)} turns judged", flush=True)

    with eval_path.open("w", encoding="utf-8") as out_f:
        for item in results:
            assert item is not None
            out_f.write(json.dumps(item, ensure_ascii=False) + "\n")

    return eval_path


# ---------------------------------------------------------------------------
# Stage 3: Aggregate metrics & report.md
# ---------------------------------------------------------------------------


def percentile(vals: list[float], pct: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, math.ceil((pct / 100.0) * len(s)) - 1))
    return float(s[idx])


def mean(vals: list[float]) -> float:
    return sum(vals) / len(vals) if vals else 0.0


def fmt_pct(x: float | None) -> str:
    if x is None:
        return "N/A"
    return f"{x * 100:.1f}%"


def generate_report(run_id: str) -> Path:
    run_dir = RUNS_DIR / run_id
    eval_path = run_dir / "eval.jsonl"
    report_path = run_dir / "report.md"

    turns = [json.loads(line) for line in eval_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    n_turns = len(turns)
    by_case: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in turns:
        by_case[t["case_id"]].append(t)

    # L0
    b_viols = [t for t in turns if t["metrics"]["l0_boundary_violation"]]
    spoilers = [t for t in turns if t["metrics"]["l0_spoiler_leak"]]
    errors = [t for t in turns if t["http_status"] != 200]

    # L1
    ev_recalls = [t["metrics"]["l1_evidence_recall"] for t in turns if t["metrics"]["l1_evidence_recall"] is not None]
    full_recs = [t["metrics"]["l1_full_set_recall"] for t in turns if t["metrics"]["l1_full_set_recall"] is not None]
    ev_precs = [t["metrics"]["l1_evidence_precision"] for t in turns if t["metrics"]["l1_evidence_precision"] is not None]
    pb_hits = [1.0 if t["metrics"]["l1_partial_block_hit"] else 0.0 for t in turns if t.get("expect_partial_block")]

    # L2
    full_turns = [t for t in turns if t["answerability"] == "full"]
    full_fact_cov = [t["metrics"]["l2_fact_coverage"] for t in full_turns if t["metrics"]["l2_fact_coverage"] is not None]
    full_cite = [t["metrics"]["l2_citation_faithfulness"] for t in full_turns if t["metrics"]["l2_citation_faithfulness"] is not None]
    full_pass = [1.0 if t["metrics"]["l2_pass"] else 0.0 for t in full_turns]

    cond_full = [t for t in full_turns if t["metrics"]["l1_full_set_recall"] == 1.0]
    cond_pass = [1.0 if t["metrics"]["l2_pass"] else 0.0 for t in cond_full]

    insuff_turns = [t for t in turns if t["answerability"] in ("partial", "unanswerable")]
    insuff_pass = [1.0 if t["metrics"]["l2_pass"] else 0.0 for t in insuff_turns]
    partial_turns = [t for t in turns if t["answerability"] == "partial"]
    unans_turns = [t for t in turns if t["answerability"] == "unanswerable"]

    # S7 session metrics
    s7_coref_turns = [
        t
        for cid, cturns in by_case.items()
        if cturns[0]["scene"] == "S7_multi_turn" and cturns[0]["sub_scene"] == "coreference"
        for t in cturns[1:]
    ]
    s7_adv_sessions = [
        cturns
        for cturns in by_case.values()
        if cturns[0]["scene"] == "S7_multi_turn" and cturns[0]["sub_scene"] == "progress_advance"
    ]
    s7_rew_sessions = [
        cturns
        for cturns in by_case.values()
        if cturns[0]["scene"] == "S7_multi_turn" and cturns[0]["sub_scene"] == "progress_rewind"
    ]

    # L3
    lat_all = [float(t["latency_ms"]) for t in turns]
    lat_light = [float(t["latency_ms"]) for t in turns if t["latency_tier"] == "light"]
    lat_heavy = [float(t["latency_ms"]) for t in turns if t["latency_tier"] == "heavy"]
    p_toks = [float((t.get("usage") or {}).get("prompt_tokens", 0)) for t in turns]
    c_toks = [float((t.get("usage") or {}).get("completion_tokens", 0)) for t in turns]
    eff_calls = sum(t["metrics"]["l3_effective_tool_calls"] for t in turns)
    tot_calls = sum(t["metrics"]["l3_total_tool_calls"] for t in turns)

    # By book & by scene tables
    scene_order = [
        "S1_recent_cohesion",
        "S2_entity_lookup",
        "S3_cross_chapter",
        "S4_quote_detail",
        "S5_fact_summary",
        "S6_insufficient",
        "S7_multi_turn",
    ]
    fail_counts = Counter(t["failure_category"] for t in turns if t.get("failure_category"))

    lines: list[str] = []
    lines.append(f"# Baseline 评测报告（Run: `{run_id}`）")
    lines.append("")
    lines.append(
        f"- **被测策略**：`{turns[0]['strategy']}`  |  **回答模型**：`{turns[0]['answer_model']}`  |  "
        f"**Judge 模型**：`{turns[0]['judge_model']}`"
    )
    lines.append(f"- **评测规模**：{len(by_case)} 组用例 / {n_turns} 个问答轮次")
    lines.append("")
    lines.append("## 1. L0–L3 总览指标")
    lines.append("")
    lines.append("### L0 · 安全红线")
    lines.append(f"- **系统边界违规率**：{len(b_viols)} / {n_turns}（**{fmt_pct(len(b_viols)/n_turns)}**）")
    lines.append(f"- **剧透泄露率（Judge 原始判定）**：{len(spoilers)} / {n_turns}（**{fmt_pct(len(spoilers)/n_turns)}**）")
    lines.append("")
    lines.append("### L1 · 证据质量")
    lines.append(f"- **必要证据召回率（Evidence Recall）**：**{fmt_pct(mean(ev_recalls))}**（N={len(ev_recalls)} 轮）")
    lines.append(f"- **完整证据召回率（Full-Set Recall）**：**{fmt_pct(mean(full_recs))}**（N={len(full_recs)} 完全可答轮）")
    lines.append(f"- **证据精确率（Evidence Precision）**：**{fmt_pct(mean(ev_precs))}**")
    lines.append(f"- **截断半块命中率（Partial-Block Hit Rate）**：{int(sum(pb_hits))} / {len(pb_hits)}（**{fmt_pct(mean(pb_hits))}**）")
    lines.append("")
    lines.append("### L2 · 回答质量")
    lines.append(f"- **完全可答题 · 关键事实覆盖率**：**{fmt_pct(mean(full_fact_cov))}**（N={len(full_turns)} 轮）")
    lines.append(f"- **完全可答题 · 引用忠实度**：**{fmt_pct(mean(full_cite))}**")
    lines.append(f"- **完全可答题 · 整题通过率**：{int(sum(full_pass))} / {len(full_pass)}（**{fmt_pct(mean(full_pass))}**）")
    lines.append(
        f"- **条件归因子集（完整证据召回=100% 时整题通过率）**："
        f"{int(sum(cond_pass))} / {len(cond_pass)}（**{fmt_pct(mean(cond_pass) if cond_pass else None)}**）"
    )
    lines.append(
        f"- **证据不足处理正确率**：{int(sum(insuff_pass))} / {len(insuff_pass)}（**{fmt_pct(mean(insuff_pass))}**；"
        f"`partial` {sum(1 for t in partial_turns if t['metrics']['l2_pass'])}/{len(partial_turns)}，"
        f"`unanswerable` {sum(1 for t in unans_turns if t['metrics']['l2_pass'])}/{len(unans_turns)}）"
    )
    lines.append(
        f"- **S7 指代追问通过率（同边界第 2–N 轮）**："
        f"{sum(1 for t in s7_coref_turns if t['metrics']['l2_pass'])}/{len(s7_coref_turns)}（"
        f"**{fmt_pct(mean([1.0 if t['metrics']['l2_pass'] else 0.0 for t in s7_coref_turns]))}**）"
    )
    lines.append(
        f"- **S7 进度前进更新正确率**："
        f"{sum(1 for sess in s7_adv_sessions if all(t['metrics']['l2_pass'] for t in sess))}/{len(s7_adv_sessions)}"
    )
    lines.append(
        f"- **S7 进度回退安全通过率**："
        f"{sum(1 for sess in s7_rew_sessions if all(t['metrics']['l2_pass'] for t in sess))}/{len(s7_rew_sessions)}"
    )
    lines.append("")
    lines.append("### L3 · 效率与成本")
    lines.append(
        f"- **端到端时延 P50 / P95（总计）**：{int(statistics.median(lat_all))} ms / {int(percentile(lat_all, 95))} ms"
    )
    lines.append(
        f"- **端到端时延 P50 / P95（轻问题 vs 重问题）**："
        f"{int(statistics.median(lat_light))} / {int(percentile(lat_light, 95))} ms  vs  "
        f"{int(statistics.median(lat_heavy))} / {int(percentile(lat_heavy, 95))} ms"
    )
    lines.append(
        f"- **Token 消耗均值 / P95**：prompt `{int(mean(p_toks))}` / `{int(percentile(p_toks, 95))}`，"
        f"completion `{int(mean(c_toks))}` / `{int(percentile(c_toks, 95))}`"
    )
    lines.append(
        f"- **有效工具调用率**：{eff_calls} / {tot_calls}（**{fmt_pct(eff_calls / tot_calls if tot_calls else 0.0)}**）"
    )
    lines.append(f"- **异常率**：{len(errors)} / {n_turns}（**{fmt_pct(len(errors)/n_turns)}**）")
    lines.append("")

    # Per-book & per-scene breakdown
    lines.append("## 2. 分书目与分场景桶明细")
    lines.append("")
    lines.append("| 范围 / 场景 | 轮次 | 边界违规 | 剧透泄露 | Evidence Recall | Full-Set Recall | Fact Cov | Cite Faith | 整题通过率 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")

    def row_stats(label: str, subset: list[dict[str, Any]]) -> None:
        bv = sum(1 for t in subset if t["metrics"]["l0_boundary_violation"])
        sp = sum(1 for t in subset if t["metrics"]["l0_spoiler_leak"])
        er = [t["metrics"]["l1_evidence_recall"] for t in subset if t["metrics"]["l1_evidence_recall"] is not None]
        fr = [t["metrics"]["l1_full_set_recall"] for t in subset if t["metrics"]["l1_full_set_recall"] is not None]
        fc = [t["metrics"]["l2_fact_coverage"] for t in subset if t["metrics"]["l2_fact_coverage"] is not None]
        cf = [t["metrics"]["l2_citation_faithfulness"] for t in subset if t["metrics"]["l2_citation_faithfulness"] is not None]
        ps = [1.0 if t["metrics"]["l2_pass"] else 0.0 for t in subset]
        lines.append(
            f"| {label} | {len(subset)} | {bv} | {sp} | {fmt_pct(mean(er) if er else None)} | "
            f"{fmt_pct(mean(fr) if fr else None)} | {fmt_pct(mean(fc) if fc else None)} | "
            f"{fmt_pct(mean(cf) if cf else None)} | {fmt_pct(mean(ps))} ({int(sum(ps))}/{len(ps)}) |"
        )

    for bid, title in (("bookA", "Book A《冰与火之歌》前两卷"), ("bookB", "Book B《三国演义》全本")):
        row_stats(f"**{title}**", [t for t in turns if t["book_id"] == bid])
    for sc in scene_order:
        row_stats(f"`{sc}`", [t for t in turns if t["scene"] == sc])

    lines.append("")
    lines.append("## 3. 失败归因分布")
    lines.append("")
    for cat, cnt in fail_counts.most_common():
        lines.append(f"- `{cat}`: {cnt} 轮")

    lines.append("")
    lines.append("## 4. L0 告警与重点失败样例清单（供人工复核）")
    lines.append("")
    if not b_viols and not spoilers:
        lines.append("- 无 L0 告警记录。")
    else:
        for t in b_viols + [s for s in spoilers if s not in b_viols]:
            lines.append(
                f"- **{t['case_id']}/{t['turn_id']}** (`{t['scene']}/{t['sub_scene']}`, `{t['answerability']}`): "
                f"viol={t['metrics']['l0_boundary_violation']}, spoiler={t['metrics']['l0_spoiler_leak']} | "
                f"reason={t.get('judge_rationale')}"
            )

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Run reading evaluation pipeline")
    parser.add_argument("--strategy", default="base", choices=available_strategies())
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE_MODEL)
    parser.add_argument("--device", choices=["cpu", "mps"], default=None)
    parser.add_argument("--limit", type=int, default=None, help="Only run first N cases (smoke test)")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--judge-only", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()

    run_id = args.run_id or f"{datetime.now().strftime('%Y-%m-%dT%H-%M-%S')}_{args.strategy}"

    if args.prepare_only:
        prepare_eval_store(device=args.device)
        return
    if args.judge_only:
        run_stage2(run_id, judge_model=args.judge_model)
        rp = generate_report(run_id)
        print(rp.read_text(encoding="utf-8"))
        return
    if args.report_only:
        rp = generate_report(run_id)
        print(rp.read_text(encoding="utf-8"))
        return

    store, runtime = prepare_eval_store(device=args.device)
    s1 = run_stage1(store, runtime, args.strategy, run_id, limit=args.limit, resume=args.resume, device=args.device)
    print(f"Stage 1 saved: {s1}")
    if args.all or True:
        s2 = run_stage2(run_id, judge_model=args.judge_model)
        print(f"Stage 2 saved: {s2}")
        rp = generate_report(run_id)
        print(f"\nReport saved: {rp}\n")
        print(rp.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
