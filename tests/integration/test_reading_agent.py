# 伴读问答集成测试：BaseStrategy 单轮零决策管线、半块防剧透检索、同段去重、多轮追问双端边界安全、进度锁与失败轨迹。
from collections.abc import Callable, Sequence
from http.client import HTTPConnection, HTTPResponse
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast
import unittest

import numpy as np

from reader.library import BookStatus, Paragraph, Position, Store
from reader.llm import ModelMessage, ModelPayload, SettingsFile
from reader.retrieval import IndexWorker, SearchDetails
from reader.strategies import (
    Answerer, BaseStrategy, ConversationTurn, ReadingResult, create_strategy,
)
from reader.tools import Evidence, ModelPassage, ToolRecord
from reader.web import ReaderServer
from tests.fixtures import FakeRetrievalRuntime, MockModelState, running, sample_book, start_mock_model_server


class ReadingAgentTest(unittest.TestCase):
    def setUp(self) -> None:
        root: Path = Path(self.enterContext(TemporaryDirectory()))
        self.store: Store = Store(root)
        book: BookStatus = self.store.import_book(sample_book())
        self.book_id: str = book["id"]
        # 通过实际保存入口写入假向量，使整书索引进入 ready，无需加载 BGE 权重。
        self.store.claim_job()
        self.store.save_batch(self.book_id, 0, [np.ones(1, dtype="<f4").tobytes()] * book["total"])
        pieces: list[Paragraph] = self.store.chapter(self.book_id, 10)["paragraphs"]
        paragraph: Paragraph = pieces[-1]
        # 已读位置落在第 11 章当前检索块中间，既测半块截断前缀，也测后面未读章节防剧透。
        self.offset: int = paragraph["start"] + paragraph["text"].index("未读密信")
        self.store.mark(self.book_id, Position(10, self.offset))
        self.model_state: MockModelState = MockModelState()
        self.requests: list[ModelPayload] = self.model_state.requests
        self.replies: list[ModelMessage | Callable[[ModelPayload], ModelMessage]] = self.model_state.replies
        self.runtime: FakeRetrievalRuntime = FakeRetrievalRuntime()

        model: ThreadingHTTPServer = self.enterContext(running(start_mock_model_server(self.model_state)))
        self.settings: SettingsFile = SettingsFile(root, root / ".env")
        self.settings.save({
            "base_url": f"http://127.0.0.1:{model.server_port}/v1",
            "model": "mock",
            "api_key": "mock",
        })
        self.reader: ReaderServer = self.enterContext(running(ReaderServer(
            ("127.0.0.1", 0), self.store, self.settings,
            IndexWorker(self.store, self.runtime),
            create_strategy("base", self.store, self.settings, self.runtime),
        )))

    def ask(
        self,
        question: str = "灯塔暗号有什么含义？",
        history: Sequence[ConversationTurn] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        payload: dict[str, object] = {"question": question}
        if history is not None:
            payload["history"] = list(history)
        return self.post("ask", payload)

    def post(self, operation: str, payload: dict[str, object]) -> tuple[int, dict[str, Any]]:
        connection: HTTPConnection = HTTPConnection("127.0.0.1", self.reader.server_port, timeout=3)
        try:
            connection.request(
                "POST", f"/api/books/{self.book_id}/{operation}", json.dumps(payload),
                {"Content-Type": "application/json"},
            )
            response: HTTPResponse = connection.getresponse()
            return response.status, json.load(response)
        finally:
            connection.close()

    def test_partial_heading_and_chapter_metadata_cannot_leak(self) -> None:
        with self.store.connect() as db:
            db.execute("UPDATE chapters SET title='第一章 密码青檀', group_title='秘密卷名'")
            db.execute("UPDATE chapters SET text='第一章 密码青檀' || substr(text,9) WHERE number=10")
        self.store.mark(self.book_id, Position(10, 3))
        self.assertEqual(self.store.chapter(self.book_id, 10)["title"], "第一章 密码青檀")
        self.replies.append({"content": "目前无法判断。"})
        status, result = self.ask("密码是什么？")
        self.assertEqual(status, 200)
        sent = json.loads(self.requests[0]["messages"][-1]["content"])
        self.assertEqual(sent["recent_passages"][-1]["text"], "第一章")
        for data in (sent, result["evidence"], result["retrieval"]):
            serialized = json.dumps(data, ensure_ascii=False)
            for forbidden in ('"title"', "青檀", "秘密卷名"):
                self.assertNotIn(forbidden, serialized)

    def test_obsolete_index_blocks_questions_before_retrieval(self) -> None:
        with self.store.connect() as db:
            db.execute("UPDATE books SET index_state='outdated', index_version=1")
        status, result = self.ask()
        self.assertEqual(status, 409)
        self.assertIn("重新上传", result["error"])
        self.assertFalse(self.runtime.queries)
        self.assertFalse(self.requests)

    def test_stale_question_returns_latest_progress_without_inference(self) -> None:
        question = "她为什么改道？"
        for bad in (None, {}, {"chapter": True, "offset": 1}, {"chapter": 0, "offset": -1}):
            self.assertEqual(self.post("ask", {"question": question, "boundary": bad})[0], 400)
        status, conflict = self.post("ask", {"question": question, "boundary": {"chapter": 9, "offset": 0}})
        self.assertEqual(status, 409)
        self.assertEqual(conflict["code"], "progress_changed")
        self.assertEqual(conflict["book"], self.store.book(self.book_id))
        self.assertFalse(self.requests)
        self.assertFalse(self.runtime.queries)
        self.replies.append({"content": "灯塔暗号。"})
        latest = {"chapter": 10, "offset": self.offset}
        self.assertEqual(self.post("ask", {"question": question, "boundary": latest})[0], 200)
        self.assertEqual(len(self.requests), 1)

    def test_base_strategy_runs_single_llm_call_with_recent_and_hybrid_search(self) -> None:
        self.replies.append({"content": "沈岚因纸条上的灯塔暗号改道 [1]，灯塔是约定好的求救暗号 [2]。"})
        status, result = self.ask("灯塔暗号")
        self.assertEqual(status, 200)
        self.assertEqual(len(self.requests), 1)
        payload: ModelPayload = self.requests[0]
        self.assertNotIn("tools", payload)
        self.assertNotIn("tool_choice", payload)
        self.assertNotIn("真凶", json.dumps(self.requests, ensure_ascii=False))
        self.assertNotIn("真凶", json.dumps(result["evidence"], ensure_ascii=False))

        user_msg: dict[str, Any] = json.loads(payload["messages"][-1]["content"])
        self.assertEqual(user_msg["question"], "灯塔暗号")
        recent_passages: list[ModelPassage] = user_msg["recent_passages"]
        retrieved_passages: list[ModelPassage] = user_msg["retrieved_passages"]
        self.assertGreaterEqual(len(recent_passages), 1)
        self.assertEqual(recent_passages[-1]["chapter"], 11)
        self.assertIn("北渡口改道", recent_passages[-1]["text"])
        self.assertNotIn("未读密信", recent_passages[-1]["text"])
        # 同段已由 read_recent 给出时，retrieved_passages 不重复发送正文
        recent_nums: set[int] = {item["number"] for item in recent_passages}
        self.assertTrue(all(item["number"] not in recent_nums for item in retrieved_passages))

        trace = result["retrieval"]
        self.assertNotIn("recent", trace)
        self.assertEqual(trace["model_requests"], 1)
        self.assertEqual(trace["call_count"], 2)
        self.assertEqual(trace["budgets"], {"recent": {"used": 1, "limit": 1}, "search": {"used": 1, "limit": 1}})
        recent_call: ToolRecord
        hybrid_call: ToolRecord
        recent_call, hybrid_call = trace["calls"]
        self.assertEqual(recent_call["tool"], "read_recent")
        self.assertEqual(hybrid_call["tool"], "search_hybrid")
        details: SearchDetails = cast(SearchDetails, hybrid_call["details"])
        self.assertEqual(set(details), {"bm25", "vector", "reranked"})
        self.assertEqual(len(hybrid_call["evidence"]), 6)

    def test_same_passage_merges_sources_and_partial_block_is_searchable(self) -> None:
        self.reader.reading.strategy = BaseStrategy(
            self.store, self.settings, self.runtime, recent_chars=200, top_k=6,
        )
        self.replies.append({"content": "第 11 章半块提到北渡口改道 [1]。"})
        status, result = self.ask("改道")
        self.assertEqual(status, 200)
        ch10_evidence: list[Evidence] = [item for item in result["evidence"] if item["chapter"] == 10]
        self.assertEqual(len(ch10_evidence), 1)
        self.assertEqual(ch10_evidence[0]["end"], self.offset)
        self.assertEqual(ch10_evidence[0]["sources"], ["recent", "retrieved"])
        self.assertNotIn("未读密信", ch10_evidence[0]["text"])
        # 半块在线编码 + 问题编码各调 1 次 embed，且绝不含未读文本
        self.assertEqual(len(self.runtime.queries), 2)
        self.assertNotIn("未读密信", "".join(self.runtime.queries))

    def test_multi_turn_history_advances_safely_and_truncates_on_rewind(self) -> None:
        self.replies.extend([
            {"content": "沈岚带着纸条出发 [1]。"},
            {"content": "她按纸条上的灯塔暗号改道 [1]。"},
            {"content": "早先灯塔是求救暗号 [1]。"},
        ])
        # 第 1 轮在第 11 章
        s1, r1 = self.ask("沈岚带了什么？")
        self.assertEqual(s1, 200)
        t1: ConversationTurn = {"question": "沈岚带了什么？", "answer": r1["answer"], "boundary": r1["boundary"]}

        # 前进到第 12 章后追问，第 1 轮历史应保留并注入消息
        self.store.mark(self.book_id, Position(11, 2))
        s2, r2 = self.ask("她为什么改道？", history=[t1])
        self.assertEqual(s2, 200)
        second_messages = self.requests[1]["messages"]
        self.assertEqual(second_messages[1], {"role": "user", "content": "沈岚带了什么？"})
        self.assertEqual(second_messages[2], {"role": "assistant", "content": r1["answer"]})

        # 回退到第 3 章，即使调用方仍传回第 11/12 章的历史，后端也必须截断丢弃，绝不注入剧透历史
        t2: ConversationTurn = {"question": "她为什么改道？", "answer": r2["answer"], "boundary": r2["boundary"]}
        t0: ConversationTurn = {"question": "第一章说了什么？", "answer": "约定了灯塔暗号。", "boundary": {"chapter": 0, "offset": 5}}
        self.store.mark(self.book_id, Position(2, 5))
        s3, _ = self.ask("现在知道会合地点吗？", history=[t0, t1, t2])
        self.assertEqual(s3, 200)
        third_messages = self.requests[2]["messages"]
        # 只保留了安全边界前的 t0，第 11/12 章的 t1/t2 被截断
        self.assertEqual([m["content"] for m in third_messages[1:-1]], ["第一章说了什么？", "约定了灯塔暗号。"])
        self.assertNotIn("沈岚带了什么", json.dumps(third_messages, ensure_ascii=False))

    def test_empty_read_scope_returns_without_calling_model(self) -> None:
        self.store.mark(self.book_id, Position(0, 0))
        status, result = self.ask("灯塔是什么？")
        self.assertEqual(status, 200)
        self.assertTrue(result["missing_evidence"])
        self.assertEqual(result["answer"], "当前已读范围内未找到依据")
        self.assertEqual(result["retrieval"]["model_requests"], 0)
        self.assertEqual(result["retrieval"]["call_count"], 0)
        self.assertEqual(len(self.requests), 0)

    def test_history_stops_at_first_unsafe_turn_before_taking_last_six(self) -> None:
        history: list[ConversationTurn] = [
            {"question": f"问题{i}", "answer": f"回答{i}", "boundary": {"chapter": 0, "offset": i}}
            for i in range(1, 9)
        ]
        # 最后一轮虽然坐标安全，但它依赖已越界的前一轮，不能重新进入上下文。
        history.extend([
            {"question": "越界", "answer": "未读内容", "boundary": {"chapter": 10, "offset": self.offset + 1}},
            {"question": "后续", "answer": "依赖越界内容", "boundary": {"chapter": 0, "offset": 1}},
        ])
        self.replies.append({"content": "回答 [1]"})
        status, _ = self.ask(history=history)
        self.assertEqual(status, 200)
        self.assertEqual(self.requests[0]["messages"][1:-1], [
            {"role": role, "content": f"{prefix}{i}"}
            for i in range(3, 9)
            for role, prefix in (("user", "问题"), ("assistant", "回答"))
        ])

    def test_empty_model_reply_returns_sent_evidence_and_releases_progress(self) -> None:
        self.replies.extend([{"content": "  "}, {"content": "灯塔是求救暗号 [1]。"}])
        status, failure = self.ask()
        self.assertEqual(status, 502)
        self.assertIn("空的回答", failure["error"])
        self.assertEqual(failure["retrieval"]["model_requests"], 1)
        sent = json.loads(self.requests[0]["messages"][-1]["content"])
        self.assertEqual(
            [(ev["number"], ev["text"]) for ev in failure["evidence"]],
            [(p["number"], p["text"]) for p in sent["recent_passages"] + sent["retrieved_passages"]],
        )
        self.assertNotIn("未读密信", json.dumps(failure, ensure_ascii=False))
        # 异常退出也要释放同书的已读位置，重试时按回退后的边界重新检索。
        boundary: dict[str, object] = {"chapter": 1, "offset": 0}
        self.assertEqual(self.post("progress", boundary)[0], 200)
        status, retry = self.ask()
        self.assertEqual(status, 200)
        self.assertEqual(retry["boundary"], boundary)
        self.assertEqual([item["chapter"] for item in retry["evidence"]], [0])
        self.assertNotIn("改道", json.dumps(self.requests[1], ensure_ascii=False))

    def test_progress_is_fixed_until_answer_finishes(self) -> None:
        progress_responses: list[int] = []
        positions: list[dict[str, object]] = [{"chapter": 4, "offset": 0}, {"chapter": 11, "offset": 0}]

        def try_moving(_: ModelPayload) -> ModelMessage:
            for position in positions:
                progress_responses.append(self.post("progress", position)[0])
            return {"content": "已读证据确认 [1]。"}

        self.replies.append(try_moving)
        status, result = self.ask("未读密信是什么？")
        self.assertEqual(status, 200)
        self.assertEqual(progress_responses, [409, 409])
        self.assertEqual(result["boundary"], {"chapter": 10, "offset": self.offset})
        self.assertNotIn("真凶", json.dumps(self.requests, ensure_ascii=False))
        status, updated = self.post("progress", positions[0])
        self.assertEqual(status, 200)
        self.assertEqual(updated["progress_chapter"], 4)

    def test_retrieval_failure_is_reported_with_call_record(self) -> None:
        self.runtime.embedding_width = 2
        status, result = self.ask("灯塔暗号")
        self.assertEqual(status, 502)
        self.assertIn("检索失败", result["error"])
        first: ToolRecord
        failed: ToolRecord
        first, failed = result["retrieval"]["calls"]
        self.assertEqual(first["tool"], "read_recent")
        self.assertGreaterEqual(len(first["evidence"]), 1)
        self.assertEqual(failed["tool"], "search_hybrid")
        self.assertIn("error", failed)
        self.assertEqual(result["evidence"], [])
        self.assertEqual(result["retrieval"]["model_requests"], 0)

    def test_custom_strategy_cannot_skip_index_and_history_guards(self) -> None:
        calls: list[tuple[Position, Sequence[ConversationTurn]]] = []

        class OtherAnswerer:
            def ask(
                self, book_id: str, question: str, history: Sequence[ConversationTurn] = (),
                *, boundary: Position,
            ) -> ReadingResult:
                calls.append((boundary, history))
                return {
                    "answer": "未找到依据", "missing_evidence": True, "evidence": [],
                    "boundary": {"chapter": boundary.chapter, "offset": boundary.offset},
                    "retrieval": {"calls": [], "call_count": 0, "model_requests": 0, "budgets": {}},
                }

        self.reader.reading.strategy = OtherAnswerer()
        ready = self.book_id
        self.book_id = self.store.import_book(sample_book("索引尚未建立"))["id"]
        self.assertEqual(self.ask()[0], 409)
        self.assertEqual(calls, [])
        self.book_id = ready
        safe: ConversationTurn = {"question": "q", "answer": "a", "boundary": {"chapter": 0, "offset": 1}}
        unsafe: ConversationTurn = {"question": "q", "answer": "越界", "boundary": {"chapter": 11, "offset": 1}}
        status, result = self.ask(history=[safe, unsafe, safe])
        self.assertEqual(status, 200)
        self.assertEqual(result["answer"], "未找到依据")
        self.assertEqual(calls, [(Position(10, self.offset), [safe])])

    def test_incomplete_or_out_of_scope_strategy_results_are_rejected(self) -> None:
        self.replies.append({"content": "回答 [1]"})
        _, valid = self.ask()

        class InvalidAnswerer:
            def ask(self, *args: object, **kwargs: object) -> dict[str, object]:
                return dict(result)

        self.reader.reading.strategy = cast(Answerer, InvalidAnswerer())
        for result in (
            {"answer": "缺少证据和边界"},
            {**valid, "boundary": {"chapter": 11, "offset": 1}},
            {**valid, "retrieval": {**valid["retrieval"], "calls": [{}]}},
            {**valid, "evidence": [{**valid["evidence"][0], "text": "未读密信"}]},
        ):
            with self.subTest(keys=result.keys()):
                status, error = self.ask()
                self.assertEqual(status, 502)
                self.assertEqual(set(error), {"error"})
                self.assertNotIn("未读密信", error["error"])
        self.assertEqual(self.post("progress", {"chapter": 1, "offset": 0})[0], 200)
