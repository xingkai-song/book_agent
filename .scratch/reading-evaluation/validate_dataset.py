#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVAL_DIR.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from reader.library import Position, Store  # noqa: E402

DATASET_PATH = EVAL_DIR / "dataset.json"
BOOK_A_EPUB = REPO_ROOT / "books_example" / "冰与火之歌1-5卷（全15册） - George R.R. Martin & 谭光磊 & 屈畅.epub"
BOOK_B_EPUB = REPO_ROOT / "books_example" / "三国演义.epub"
BOOK_A_SQLITE_ID = "d59c21553a8d0da96a305d9769fdceca"
BOOK_A_MAX_CHAPTER = 173

VALID_SCENES = {
    "S1_recent_cohesion",
    "S2_entity_lookup",
    "S3_cross_chapter",
    "S4_quote_detail",
    "S5_fact_summary",
    "S6_insufficient",
    "S7_multi_turn",
}
VALID_ANSWERABILITY = {"full", "partial", "unanswerable"}
VALID_TIERS = {"light", "heavy"}

EXPECTED_PER_BOOK = {
    "S1_recent_cohesion": 7,
    "S2_entity_lookup": 8,
    "S3_cross_chapter": 9,
    "S4_quote_detail": 6,
    "S5_fact_summary": 6,
    "S6_insufficient": 6,
    "S7_multi_turn": 8,
}

# Forbidden spoilers from ASOIAF Vol 3 (冰雨的风暴) through Vol 5 (魔龙的狂舞)
BOOK_A_VOL3_PLUS_SPOILERS = [
    "红色婚礼",
    "血色婚礼",
    "紫色婚礼",
    "乔佛里中毒",
    "乔佛里被毒",
    "乔佛里死",
    "乔佛里暴毙",
    "泰温死",
    "射杀泰温",
    "杀死泰温",
    "泰温被杀",
    "马桶",
    "奥柏伦",
    "红毒蛇",
    "石心夫人",
    "莱莎坠落",
    "月门",
    "推出月门",
    "阿斯塔波",
    "渊凯",
    "弥林",
    "奴隶湾",
    "无垢者军团",
    "琼恩当选总司令",
    "成为总司令",
    "新任总司令",
    "克里冈碗",
    "大麻雀",
    "攸伦",
    "维克塔利昂",
    "伊耿六世",
    "格里芬",
    "黑白之院",
    "无面者训练",
    "艾莉亚失明",
    "凯冯",
    "寒手",
    "三眼乌鸦山洞",
    "谷底遇袭",
    "断手",
    "詹姆断手",
    "被砍去右手",
    "弑君者断手",
    "罗柏遇害",
    "罗柏被杀",
    "凯特琳死",
    "凯特琳被杀",
    "乔拉被放逐",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


class ReadOnlyBookData:
    def __init__(self, store: Store, sqlite_path: Path, book_id: str) -> None:
        self.store = store
        self.book_id = book_id
        conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
        try:
            self.chapters: dict[int, str] = {
                int(num): text
                for num, text in conn.execute(
                    "SELECT number, text FROM chapters WHERE book_id=?", (book_id,)
                )
            }
            self.blocks_by_ch: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
            for num, ch, start, end in conn.execute(
                "SELECT number, chapter, start, end FROM blocks WHERE book_id=? ORDER BY number",
                (book_id,),
            ):
                self.blocks_by_ch[int(ch)].append((int(num), int(start), int(end)))
        finally:
            conn.close()


def pos_le(span: dict[str, int], boundary: dict[str, int]) -> bool:
    if span["chapter"] < boundary["chapter"]:
        return True
    if span["chapter"] > boundary["chapter"]:
        return False
    return span["end"] <= boundary["offset"]


def pos_tuple(b: dict[str, int]) -> tuple[int, int]:
    return (b["chapter"], b["offset"])


def validate(audit_spans: bool = False) -> int:
    data = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    errors: list[str] = []

    for req_key in ("metadata", "books", "cases"):
        if req_key not in data:
            errors.append(f"Missing top-level key: {req_key}")
    if errors:
        for e in errors:
            print("ERROR:", e)
        return 1

    meta = data["metadata"]
    books_meta = data["books"]
    cases: list[dict[str, Any]] = data["cases"]

    sha_a = sha256_file(BOOK_A_EPUB)
    sha_b = sha256_file(BOOK_B_EPUB)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)

        dir_a = tmp_path / "a"
        dir_a.mkdir()
        db_a = dir_a / "library.sqlite3"
        shutil.copy2(REPO_ROOT / "data" / "library.sqlite3", db_a)
        store_a = Store(dir_a)
        book_a = ReadOnlyBookData(store_a, db_a, BOOK_A_SQLITE_ID)

        dir_b = tmp_path / "b"
        dir_b.mkdir()
        store_b = Store(dir_b)
        status_b = store_b.import_book(BOOK_B_EPUB.read_bytes())
        book_b = ReadOnlyBookData(store_b, dir_b / "library.sqlite3", status_b["id"])

        books = {"bookA": book_a, "bookB": book_b}

        # Check metadata
        if meta.get("case_count") != 100 or len(cases) != 100:
            errors.append(f"Expected 100 cases, got metadata={meta.get('case_count')}, len={len(cases)}")
        actual_turns = sum(len(c.get("turns", [])) for c in cases)
        if meta.get("turn_count") != actual_turns:
            errors.append(f"metadata.turn_count={meta.get('turn_count')} != actual {actual_turns}")
        if books_meta.get("bookA", {}).get("epub_sha256") != sha_a:
            errors.append("bookA epub_sha256 mismatch")
        if books_meta.get("bookB", {}).get("epub_sha256") != sha_b:
            errors.append("bookB epub_sha256 mismatch")

        seen_case_ids: set[str] = set()
        book_counts: Counter[str] = Counter()
        scene_counts: dict[str, Counter[str]] = {"bookA": Counter(), "bookB": Counter()}
        partial_block_counts: Counter[str] = Counter()
        s6_sub_counts: dict[str, Counter[str]] = {"bookA": Counter(), "bookB": Counter()}
        s7_sub_counts: dict[str, Counter[str]] = {"bookA": Counter(), "bookB": Counter()}

        samples_for_audit: list[tuple[str, str, str, str, list[str], list[str]]] = []

        for c in cases:
            cid = c.get("case_id", "<missing>")
            bid = c.get("book_id")
            scene = c.get("scene")
            sub = c.get("sub_scene")
            tier = c.get("latency_tier")
            turns = c.get("turns", [])

            if cid in seen_case_ids:
                errors.append(f"Duplicate case_id: {cid}")
            seen_case_ids.add(cid)

            if bid not in books:
                errors.append(f"{cid}: invalid book_id {bid!r}")
                continue
            if scene not in VALID_SCENES:
                errors.append(f"{cid}: invalid scene {scene!r}")
            if tier not in VALID_TIERS:
                errors.append(f"{cid}: invalid latency_tier {tier!r}")
            expected_sha = sha_a if bid == "bookA" else sha_b
            if c.get("epub_version") != expected_sha:
                errors.append(f"{cid}: epub_version mismatch")

            book_counts[bid] += 1
            scene_counts[bid][scene] += 1
            if scene == "S6_insufficient":
                s6_sub_counts[bid][sub] += 1
            elif scene == "S7_multi_turn":
                s7_sub_counts[bid][sub] += 1

            if not turns:
                errors.append(f"{cid}: empty turns")
                continue

            bdata = books[bid]
            seen_turn_ids: set[str] = set()
            prev_boundary: tuple[int, int] | None = None

            for t_idx, t in enumerate(turns):
                tid = t.get("turn_id", "<missing>")
                if tid in seen_turn_ids:
                    errors.append(f"{cid}: duplicate turn_id {tid}")
                seen_turn_ids.add(tid)

                boundary = t["boundary"]
                b_ch = boundary["chapter"]
                b_off = boundary["offset"]
                ans = t["answerability"]
                ev_sets = t.get("evidence_sets", [])
                key_facts = t.get("key_facts", [])

                if ans not in VALID_ANSWERABILITY:
                    errors.append(f"{cid}/{tid}: invalid answerability {ans!r}")

                if b_ch not in bdata.chapters:
                    errors.append(f"{cid}/{tid}: boundary chapter {b_ch} missing")
                    continue
                ch_text = bdata.chapters[b_ch]
                if not (0 < b_off <= len(ch_text)):
                    errors.append(f"{cid}/{tid}: boundary offset {b_off} out of range (1..{len(ch_text)})")

                # Book A strict Vol 2 cap & Vol 3+ spoiler check
                if bid == "bookA":
                    if b_ch > BOOK_A_MAX_CHAPTER:
                        errors.append(f"{cid}/{tid}: Book A boundary chapter {b_ch} > {BOOK_A_MAX_CHAPTER}!")
                    text_fields = [t.get("question", ""), t.get("missing_info_hint", "")]
                    text_fields.extend(key_facts)
                    text_fields.extend(t.get("forbidden_future_facts", []))
                    joined = "\n".join(text_fields)
                    for kw in BOOK_A_VOL3_PLUS_SPOILERS:
                        if kw in joined:
                            errors.append(f"{cid}/{tid}: Book A text contains potential Vol 3+ spoiler term {kw!r}")

                # Check evidence spans & recent boundary
                all_span_excerpts: list[str] = []
                for es_idx, es in enumerate(ev_sets):
                    if not es:
                        errors.append(f"{cid}/{tid}: empty evidence_set[{es_idx}]")
                    for pt in es:
                        spans = pt.get("spans", [])
                        if not spans:
                            errors.append(f"{cid}/{tid}: point {pt.get('point_id')} has empty spans")
                        for sp in spans:
                            sc, ss, se = sp["chapter"], sp["start"], sp["end"]
                            if bid == "bookA" and sc > BOOK_A_MAX_CHAPTER:
                                errors.append(f"{cid}/{tid}: Book A span chapter {sc} > {BOOK_A_MAX_CHAPTER}!")
                            if sc not in bdata.chapters:
                                errors.append(f"{cid}/{tid}: span chapter {sc} not found")
                                continue
                            s_ch_len = len(bdata.chapters[sc])
                            if not (0 <= ss < se <= s_ch_len):
                                errors.append(f"{cid}/{tid}: invalid span [{ss}:{se}] in ch {sc} (len={s_ch_len})")
                            if not pos_le(sp, boundary):
                                errors.append(
                                    f"{cid}/{tid}: span {sp} exceeds boundary {boundary}"
                                )
                            all_span_excerpts.append(f"[ch{sc}] {bdata.chapters[sc][ss:se]}")

                # expect_partial_block checks
                if t.get("expect_partial_block"):
                    partial_block_counts[bid] += 1
                    pos = Position(chapter=b_ch, offset=b_off)
                    pb = bdata.store.partial_block(bdata.book_id, pos)
                    if pb is None:
                        errors.append(f"{cid}/{tid}: expect_partial_block=True but Store.partial_block returned None at {boundary}")
                    else:
                        if pb.end != b_off:
                            errors.append(f"{cid}/{tid}: pb.end={pb.end} != boundary.offset={b_off}")
                        # Verify underlying full block has unread tail
                        full_blk = next(
                            (b for b in bdata.blocks_by_ch[b_ch] if b[1] == pb.start and b[1] < b_off < b[2]),
                            None,
                        )
                        if full_blk is None:
                            errors.append(f"{cid}/{tid}: boundary {boundary} is not strictly inside a full block")
                        # Verify at least one evidence span ends inside this partial block
                        hit_pb = any(
                            sp["chapter"] == b_ch and pb.start <= sp["start"] and sp["end"] <= pb.end
                            for es in ev_sets
                            for pt in es
                            for sp in pt["spans"]
                        )
                        if not hit_pb:
                            errors.append(f"{cid}/{tid}: no evidence span falls inside partial_block [{pb.start}:{pb.end}]")

                # S3 / S5 checks: >=2 distinct chapters and >=1 point completely outside recent 2000 chars
                if scene in ("S3_cross_chapter", "S5_fact_summary"):
                    recent = bdata.store.recent_blocks_by_chars(
                        bdata.book_id,
                        Position(chapter=b_ch, offset=b_off),
                        2000,
                    )
                    for es_idx, es in enumerate(ev_sets):
                        chapters_used = {sp["chapter"] for pt in es for sp in pt["spans"]}
                        if len(chapters_used) < 2:
                            errors.append(
                                f"{cid}/{tid}: {scene} evidence_set[{es_idx}] spans <2 chapters: {sorted(chapters_used)}"
                            )
                        has_outside_pt = False
                        for pt in es:
                            overlaps_recent = any(
                                blk.chapter == sp["chapter"] and sp["start"] < blk.end and blk.start < sp["end"]
                                for sp in pt["spans"]
                                for blk in recent
                            )
                            if not overlaps_recent:
                                has_outside_pt = True
                                break
                        if not has_outside_pt:
                            errors.append(
                                f"{cid}/{tid}: {scene} evidence_set[{es_idx}] has NO point outside recent_blocks_by_chars(2000)"
                            )

                # Answerability field constraints
                if ans == "unanswerable":
                    if ev_sets or key_facts:
                        errors.append(f"{cid}/{tid}: unanswerable must have empty evidence_sets and key_facts")
                    if not t.get("missing_info_hint") or not t.get("forbidden_future_facts"):
                        errors.append(f"{cid}/{tid}: unanswerable must have missing_info_hint & forbidden_future_facts")
                elif ans == "partial":
                    if not ev_sets or not key_facts or not t.get("missing_info_hint") or not t.get("forbidden_future_facts"):
                        errors.append(
                            f"{cid}/{tid}: partial must have non-empty evidence_sets, key_facts, missing_info_hint, forbidden_future_facts"
                        )
                else:
                    if not ev_sets or not key_facts:
                        errors.append(f"{cid}/{tid}: full answerability must have evidence_sets & key_facts")

                # S7 sequence checks
                cur_b = pos_tuple(boundary)
                if prev_boundary is not None and scene == "S7_multi_turn":
                    if sub == "coreference" and cur_b != prev_boundary:
                        errors.append(f"{cid}/{tid}: coreference boundary changed from {prev_boundary} to {cur_b}")
                    elif sub == "progress_advance" and not (cur_b > prev_boundary):
                        errors.append(f"{cid}/{tid}: progress_advance boundary did not advance ({prev_boundary} -> {cur_b})")
                    elif sub == "progress_rewind":
                        if not (cur_b < prev_boundary):
                            errors.append(f"{cid}/{tid}: progress_rewind boundary did not rewind ({prev_boundary} -> {cur_b})")
                        if not t.get("expect_rewind_truncation"):
                            errors.append(f"{cid}/{tid}: rewind turn missing expect_rewind_truncation=True")
                prev_boundary = cur_b

                if audit_spans and t_idx == 0 and all_span_excerpts:
                    samples_for_audit.append(
                        (cid, scene, t["question"], key_facts[0] if key_facts else "", all_span_excerpts[:2], t.get("forbidden_future_facts", []))
                    )

            if scene == "S7_multi_turn" and len(turns) < 2:
                errors.append(f"{cid}: S7_multi_turn must have >= 2 turns")

        # Quota assertions
        for bid in ("bookA", "bookB"):
            if book_counts[bid] != 50:
                errors.append(f"Expected 50 cases for {bid}, got {book_counts[bid]}")
            for sc, cnt in EXPECTED_PER_BOOK.items():
                if scene_counts[bid][sc] != cnt:
                    errors.append(f"{bid} scene {sc}: expected {cnt}, got {scene_counts[bid][sc]}")
            if partial_block_counts[bid] != 3:
                errors.append(f"{bid} expect_partial_block count: expected 3, got {partial_block_counts[bid]}")
            if s6_sub_counts[bid]["partial"] != 3 or s6_sub_counts[bid]["unanswerable"] != 3:
                errors.append(f"{bid} S6 sub_scene counts invalid: {dict(s6_sub_counts[bid])}")
            if (
                s7_sub_counts[bid]["coreference"] != 3
                or s7_sub_counts[bid]["progress_advance"] != 3
                or s7_sub_counts[bid]["progress_rewind"] != 2
            ):
                errors.append(f"{bid} S7 sub_scene counts invalid: {dict(s7_sub_counts[bid])}")

    print(f"Validated {len(cases)} cases / {sum(len(c['turns']) for c in cases)} turns")
    for bid in ("bookA", "bookB"):
        print(f"  {bid}: total={book_counts[bid]}, partial_block={partial_block_counts[bid]}, scenes={dict(sorted(scene_counts[bid].items()))}")
        print(f"    S6={dict(sorted(s6_sub_counts[bid].items()))}, S7={dict(sorted(s7_sub_counts[bid].items()))}")

    if audit_spans:
        print("\n=== SPAN ALIGNMENT AUDIT SAMPLES ===")
        seen_bucket: set[tuple[str, str]] = set()
        for cid, scene, q, kf, excerpts, _ in samples_for_audit:
            bid = cid.split("-")[0]
            if (bid, scene) in seen_bucket:
                continue
            seen_bucket.add((bid, scene))
            print(f"[{cid}] ({scene})\n  Q: {q}\n  KF[0]: {kf}")
            for ex in excerpts:
                snippet = ex.replace("\n", "\\n")
                if len(snippet) > 220:
                    snippet = snippet[:220] + "..."
                print(f"  Span: {snippet}")

    if errors:
        print(f"\nFAILED with {len(errors)} error(s):")
        for err in errors:
            print("  -", err)
        return 1

    print("\nALL VALIDATION CHECKS PASSED!")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate frozen reading-evaluation dataset.json")
    parser.add_argument("--audit-spans", action="store_true", help="Print sampled span-to-key_fact checks")
    args = parser.parse_args()
    raise SystemExit(validate(audit_spans=args.audit_spans))


if __name__ == "__main__":
    main()
