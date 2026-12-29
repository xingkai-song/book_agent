"""在多人版实际索引和已读快照上验证工具与问答策略。"""
from dataclasses import replace
from tempfile import TemporaryDirectory

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TestCase, override_settings

from backend.engine.validation import validate_payload
from backend.engine.domain import Block, CURRENT_INDEX_VERSION, Position
from backend.engine.ports import ModelRequestError
from backend.engine.strategies import BaseStrategy, ConversationTurn, filter_safe_history
from backend.engine.tools import (
    InvalidToolArguments,
    ReadingContext,
    Tool,
    ToolArguments,
    ToolSession,
    make_hybrid_search_tool,
    make_keyword_search_tool,
    make_read_recent_tool,
    make_vector_search_tool,
)
from backend.workers.indexing import index_once
from backend.models import Book, Chapter, IndexJob
from backend.library.read_store import ReadStore
from tests.fixtures import FakeRetrievalRuntime, call_tool, sample_book


class BuiltinToolsAndContextTest(TestCase):
    def setUp(self):
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(TemporaryDirectory())))
        data = sample_book()
        name = default_storage.save("test.epub", ContentFile(data))
        book = Book.objects.create(digest="test", object_name=name, size=len(data))
        job = IndexJob.objects.create(book=book, version=CURRENT_INDEX_VERSION)
        index_once(FakeRetrievalRuntime())
        job.refresh_from_db()
        self.assertEqual(job.state, "ready", job.error)
        self.book_id = str(book.pk)
        self.offset = Chapter.objects.get(book=book, number=10).text.index("未读密信")
        self.boundary = Position(10, self.offset)
        self.store = ReadStore(job, self.boundary)
        self.runtime = FakeRetrievalRuntime()
        self.context = ReadingContext(self.book_id, self.boundary, self.store, self.runtime)

    def test_strategy_sends_only_read_evidence_once(self):
        requests = []

        def generate(payload):
            requests.append(payload)
            return {"content": "回答 [1]"}

        strategy = BaseStrategy(self.store, self.runtime, generate=generate)
        result = strategy.ask(self.book_id, "北渡口改道", boundary=self.boundary)
        self.assertEqual(len(requests), 1)
        self.assertIn("北渡口改道", str(requests))
        self.assertNotIn("未读密信", str(requests))
        self.assertEqual(result["answer"], "回答 [1]")
        self.assertEqual(result["retrieval"]["call_count"], 2)

    def test_rejects_forged_result_before_publication(self):
        strategy = BaseStrategy(self.store, self.runtime, generate=lambda _: {"content": "回答"})
        result = strategy.ask(self.book_id, "灯塔", boundary=self.boundary)
        validate_payload(self.store, self.book_id, self.boundary, result)
        result["evidence"][0]["text"] = "伪造原文"
        with self.assertRaises(ModelRequestError):
            validate_payload(self.store, self.book_id, self.boundary, result)

    def test_history_truncates_before_applying_limit(self):
        history: list[ConversationTurn] = [{"question": str(i), "answer": "回答", "boundary": {"chapter": i, "offset": 0}}
                   for i in range(12)]
        self.assertEqual(filter_safe_history(history + history[:1], self.boundary), history[5:11])

    def test_reading_context_includes_partial_block_and_caches_per_vector_flag(self) -> None:
        first = self.context.read_blocks(include_vectors=False)
        second = self.context.read_blocks(include_vectors=False)
        self.assertIs(first, second)
        self.assertEqual(self.runtime.queries, [])
        self.assertEqual(first[-1].chapter, 10)
        self.assertEqual(first[-1].end, self.offset)
        self.assertIn("北渡口改道", first[-1].text)
        self.assertNotIn("未读密信", first[-1].text)
        self.assertIsNone(first[0].vector)

        with_vecs = self.context.read_blocks(include_vectors=True)
        self.assertIsNot(first, with_vecs)
        self.assertTrue(all(block.vector is not None for block in with_vecs))
        # 仅在线编码了截断后的第 11 章半块，绝不包含未读尾部
        self.assertEqual(len(self.runtime.queries), 1)
        self.assertNotIn("未读密信", self.runtime.queries[0])

    def test_four_rebuilt_tools_schemas_and_invoke_plus_execute(self) -> None:
        tools: list[Tool] = [
            make_read_recent_tool(),
            make_keyword_search_tool(),
            make_vector_search_tool(),
            make_hybrid_search_tool(),
        ]
        schemas = {tool.name: tool.schema() for tool in tools}
        self.assertEqual(schemas["read_recent"]["function"]["parameters"]["required"], [])
        self.assertEqual(schemas["search_keywords"]["function"]["parameters"]["required"], ["keywords"])
        self.assertEqual(schemas["search_vectors"]["function"]["parameters"]["required"], ["query"])
        self.assertEqual(schemas["search_hybrid"]["function"]["parameters"]["required"], ["query"])

        session: ToolSession = ToolSession(tools, self.context, budgets={"recent": 2, "search": 4})

        # 直接 invoke read_recent 与 search_hybrid（省略可选参数走默认值）
        recent = session.invoke("read_recent", {"max_chars": 200})
        self.assertEqual(recent[-1]["chapter"], 10)
        self.assertEqual(recent[-1]["end"], self.offset)
        self.assertEqual(session.calls[0]["details"]["read_count"], len(recent))
        read_chars = session.calls[0]["details"]["read_chars"]
        assert isinstance(read_chars, int)
        self.assertGreater(read_chars, 0)

        # 半块内容也能被关键词与混合搜索命中，但绝不泄露未读内容
        kw_res = session.execute(call_tool("k1", "search_keywords", {"keywords": ["北渡口改道"], "top_k": 2}))
        assert "passages" in kw_res
        self.assertEqual([p["chapter"] for p in kw_res["passages"]], [11])

        vec_res = session.execute(call_tool("v1", "search_vectors", {"query": "求救暗号", "top_k": 3}))
        assert "passages" in vec_res
        self.assertEqual(len(vec_res["passages"]), 3)

        hyb = session.invoke("search_hybrid", {"query": "灯塔暗号", "top_k": 2})
        self.assertEqual(len(hyb), 2)
        self.assertIn("bm25", session.calls[-1]["details"])
        self.assertIn("reranked", session.calls[-1]["details"])

        trace = session.trace(1)
        self.assertNotIn("recent", trace)
        self.assertEqual(trace["call_count"], 4)
        self.assertEqual(trace["budgets"], {"recent": {"used": 1, "limit": 2}, "search": {"used": 3, "limit": 4}})

    def test_pluggable_custom_tool_budget_and_error_paths(self) -> None:
        def fetch_chapter_lead(args: ToolArguments, ctx: ReadingContext) -> tuple[list[Block], dict[str, object]]:
            target_ch: object = args["chapter"]
            if type(target_ch) is not int or target_ch < 1:
                raise InvalidToolArguments("chapter 应为正整数。")
            matched: list[Block] = [
                block for block in ctx.read_blocks(include_vectors=False)
                if block.chapter == target_ch - 1
            ]
            return matched[:1], {"chapter_lookup": target_ch}

        custom_tool: Tool = Tool(
            name="read_chapter_lead",
            description="读取指定已读章节的开头。",
            parameters={"chapter": {"type": "integer", "minimum": 1}},
            budget="outline",
            execute=fetch_chapter_lead,
        )
        session: ToolSession = ToolSession(
            [make_read_recent_tool(), custom_tool],
            self.context,
            budgets={"recent": 1, "outline": 2},
        )
        res1 = session.execute(call_tool("c1", "read_chapter_lead", {"chapter": 1}))
        assert "passages" in res1
        self.assertEqual(res1["remaining_calls"], 1)

        bad = session.execute(call_tool("c2", "read_chapter_lead", {"chapter": 0}))
        self.assertIn("error", bad)
        self.assertEqual([s["function"]["name"] for s in session.available()], ["read_recent"])
        over = session.execute(call_tool("c3", "read_chapter_lead", {"chapter": 1}))
        self.assertEqual(over, {"error": "该工具的调用额度已用完。"})

        with self.assertRaises(InvalidToolArguments):
            session.invoke("read_chapter_lead", {"chapter": 1})

        snap = session.evidence_snapshot()
        snap[0]["sources"].append("recent")
        self.assertEqual(list(session.evidence.values())[0]["sources"], ["retrieved"])

    def test_unsafe_tool_results_are_rejected_before_recording_any_evidence(self) -> None:
        blocks = self.context.read_blocks(include_vectors=False)
        last = blocks[-1]
        for bad in (
            replace(last, end=last.end + 1, text=last.text + "未"),
            replace(last, chapter=last.chapter + 1),
            replace(last, text="伪" * len(last.text)),
            replace(last, start=-1),
        ):
            with self.subTest(block=bad):
                tool = Tool("bad", "越界", {}, "test", lambda args, ctx: ([blocks[0], bad], {}))
                session = ToolSession([tool], self.context, budgets={"test": 2})
                with self.assertRaises(ModelRequestError):
                    session.invoke("bad")
                with self.assertRaises(ModelRequestError):
                    session.execute(call_tool("id", "bad", {}))
                self.assertFalse(session.evidence)
                self.assertTrue(all("error" in call and not call["details"] for call in session.calls))

    def test_unsafe_candidate_is_not_returned_in_trace(self) -> None:
        candidate = {"chapter": 11, "start": 0, "end": 5, "rank": 1, "score": 1.0, "block": 12}
        tool = Tool("bad", "越界候选", {}, "test", lambda args, ctx: ([], {"vector": [candidate]}))
        session = ToolSession([tool], self.context, budgets={"test": 1})
        with self.assertRaises(ModelRequestError):
            session.invoke("bad")
        self.assertEqual(session.calls[0]["details"], {})

    def test_runtime_exception_is_recorded_and_converted_to_model_request_error(self) -> None:
        def explode(_args: ToolArguments, _ctx: ReadingContext) -> tuple[list[Block], dict[str, object]]:
            raise RuntimeError("boom")

        boom_tool: Tool = Tool(
            name="boom", description="fails", parameters={}, budget="custom", execute=explode,
        )
        session: ToolSession = ToolSession([boom_tool], self.context, budgets={"custom": 1})
        with self.assertRaises(ModelRequestError):
            session.invoke("boom", {})
        self.assertIn("error", session.calls[0])
