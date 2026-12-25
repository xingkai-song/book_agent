"""离线复跑检索评测。使用独立评测库副本、真实本地 BGE 和本地问答替身。输出 CSV。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import csv
import json
from pathlib import Path
from queue import Queue
import shutil
import sys
from tempfile import TemporaryDirectory
from typing import Any

from reader.library import Store
from reader.llm import SettingsFile
from reader.retrieval import IndexWorker, ModelRuntime
from reader.strategies import create_strategy
from reader.web import ReaderServer
from tests.fixtures import MockModelState, running, start_mock_model_server
from run_eval import (
    DATASET_PATH, EVAL_STORE_DIR, REPO_ROOT, check_boundary_violation,
    compute_stage1_metrics, http_json,
)


def replay_case(case: dict[str, Any], book_id: str, server: ReaderServer, model: MockModelState) -> list[list[Any]]:
    url = f"http://127.0.0.1:{server.server_port}/api/books/{book_id}"
    rows = []
    history: list[dict[str, Any]] = []
    for turn in case["turns"]:
        case_id, turn_id = case["case_id"], turn["turn_id"]
        boundary = turn["boundary"]
        status, _ = http_json(url + "/progress", boundary)
        if status != 200:
            raise RuntimeError(f"{case_id}/{turn_id} 进度更新失败，HTTP {status}")
        model.requests.clear()
        model.replies.append({"content": f"本地测试占位 {case_id}/{turn_id}"})
        status, result = http_json(url + "/ask", {"question": turn["question"], "history": history, "boundary": boundary})
        if status != 200 or result["boundary"] != boundary or len(model.requests) != 1:
            raise RuntimeError(f"{case_id}/{turn_id} 问答异常，HTTP {status}，{result.get('error', '')}")

        messages = model.requests[0]["messages"]
        payload = json.loads(messages[-1]["content"])
        if '"title":' in json.dumps([result["evidence"], result["retrieval"]]):
            raise AssertionError(f"{case_id}/{turn_id} 证据或检索轨迹中存在章标题")
        expected = [
            {"number": e["number"], "text": e["text"], "chapter": e["chapter"] + 1}
            for e in result["evidence"]
        ]
        if payload["recent_passages"] + payload["retrieved_passages"] != expected:
            raise AssertionError(f"{case_id}/{turn_id} 发送给模型的片段与返回证据不同")
        with server.store.connect() as connection:
            for item in result["evidence"]:
                original = connection.execute(
                    "SELECT substr(text, ?, ?) FROM chapters WHERE book_id=? AND number=?",
                    (item["start"] + 1, item["end"] - item["start"], book_id, item["chapter"]),
                ).fetchone()[0]
                if item["text"] != original:
                    raise AssertionError(f"{case_id}/{turn_id} 证据与原文坐标不符")

        past = [
            h for h in history if (h["boundary"]["chapter"], h["boundary"]["offset"])
            > (boundary["chapter"], boundary["offset"])
        ]
        violation, rewind = check_boundary_violation(
            result, boundary, expect_rewind=bool(turn.get("expect_rewind_truncation")),
            recorded_messages=messages, out_of_bound_turns=past,
        )
        metrics = compute_stage1_metrics(server.store, book_id, turn, result, boundary_violation=violation)
        rows.append([
            case_id, turn_id, turn["answerability"], violation, metrics["l1_evidence_recall"],
            metrics["l1_full_set_recall"], metrics["l1_partial_block_hit"], rewind,
        ])
        history.append({"question": turn["question"], "answer": result["answer"], "boundary": boundary})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", help="仅复跑指定 case_id，保留题内连续追问")
    parser.add_argument("--workers", type=int, choices=(1, 2), default=2, help="并发题数，每题内的追问仍顺序执行")
    args = parser.parse_args()
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    cases = [case for case in dataset["cases"] if not args.case or case["case_id"] == args.case]
    if not cases:
        parser.error("找不到对应的题目")
    source = EVAL_STORE_DIR / "library.sqlite3"
    if not source.is_file():
        parser.error("需要已建好两本书向量的独立评测库 eval_store/library.sqlite3")
    wal = source.with_name(source.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        parser.error("评测库有未合并的写入，请在建库结束后复跑")
    # 两个独立的书库副本、进度和问答替身共享一个带锁的 BGE 实例。
    # 一题等待 GPU 时，另一题可同时取文、做 BM25 分词或校验证据。
    workers = min(args.workers, len(cases))
    available: Queue[tuple[ReaderServer, MockModelState]] = Queue()
    with ExitStack() as stack:
        runtime = ModelRuntime(REPO_ROOT / "models")
        for _ in range(workers):
            root = Path(stack.enter_context(TemporaryDirectory()))
            shutil.copyfile(source, root / "library.sqlite3")
            store = Store(root)
            state = MockModelState()
            mock = stack.enter_context(running(start_mock_model_server(state)))
            settings = SettingsFile(root, root / ".env")
            settings.save({"base_url": f"http://127.0.0.1:{mock.server_port}/v1", "api_key": "dummy", "model": "local"})
            strategy = create_strategy("base", store, settings, runtime)
            server = ReaderServer(("127.0.0.1", 0), store, settings, IndexWorker(store, runtime), strategy)
            available.put((stack.enter_context(running(server)), state))

        def run(case: dict[str, Any]) -> list[list[Any]]:
            reader, model = available.get()
            try:
                return replay_case(case, dataset["books"][case["book_id"]]["sqlite_book_id"], reader, model)
            finally:
                available.put((reader, model))

        with ThreadPoolExecutor(max_workers=workers) as pool:
            print("case_id,turn_id,answerability,boundary_violation,evidence_recall,full_set_recall,partial_block_hit,rewind_ok")
            writer = csv.writer(sys.stdout, lineterminator="\n")
            for rows in pool.map(run, cases):
                writer.writerows(rows)
                sys.stdout.flush()


if __name__ == "__main__":
    main()
