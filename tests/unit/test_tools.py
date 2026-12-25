# 伴读工具单元测试：4 个重建工具、可选参数校验、ReadingContext 半块纳入与在线编码、invoke/execute 双路径、去重编号。
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from reader.library import Block, BookStatus, Paragraph, Position, Store
from reader.llm import ModelRequestError
from reader.tools import (
    DEFAULT_RECENT_CHARS,
    DEFAULT_TOP_K,
    InvalidToolArguments,
    ReadingContext,
    Tool,
    ToolArguments,
    ToolSession,
    keywords_arg,
    make_hybrid_search_tool,
    make_keyword_search_tool,
    make_read_recent_tool,
    make_vector_search_tool,
    optional_keywords_arg,
    query_arg,
    recent_chars_arg,
    top_k_arg,
)
from tests.fixtures import FakeRetrievalRuntime, call_tool, sample_book


class ToolArgumentValidationTest(unittest.TestCase):
    def test_argument_validators(self) -> None:
        self.assertEqual(query_arg({"query": " 灯塔 "}), "灯塔")
        with self.assertRaises(InvalidToolArguments):
            query_arg({"query": "   "})
        with self.assertRaises(InvalidToolArguments):
            query_arg({"query": 123})

        self.assertEqual(keywords_arg({"keywords": [" 灯塔 ", "北渡口"]}), ["灯塔", "北渡口"])
        self.assertIsNone(optional_keywords_arg({}))
        self.assertIsNone(optional_keywords_arg({"keywords": None}))
        self.assertEqual(optional_keywords_arg({"keywords": ["灯塔"]}), ["灯塔"])
        with self.assertRaises(InvalidToolArguments):
            keywords_arg({"keywords": []})
        with self.assertRaises(InvalidToolArguments):
            optional_keywords_arg({"keywords": []})
        with self.assertRaises(InvalidToolArguments):
            keywords_arg({"keywords": ["  "]})
        with self.assertRaises(InvalidToolArguments):
            keywords_arg({"keywords": [f"k{i}" for i in range(13)]})

        self.assertEqual(recent_chars_arg({}), DEFAULT_RECENT_CHARS)
        self.assertEqual(recent_chars_arg({"max_chars": 1500}), 1500)
        for bad_chars in (True, 199, 8001, "1000"):
            with self.assertRaises(InvalidToolArguments):
                recent_chars_arg({"max_chars": bad_chars})

        self.assertEqual(top_k_arg({}), DEFAULT_TOP_K)
        self.assertEqual(top_k_arg({"top_k": 3}), 3)
        for bad_k in (True, 0, 13, "3"):
            with self.assertRaises(InvalidToolArguments):
                top_k_arg({"top_k": bad_k})


class BuiltinToolsAndContextTest(unittest.TestCase):
    def setUp(self) -> None:
        root: Path = Path(self.enterContext(TemporaryDirectory()))
        self.store: Store = Store(root)
        book: BookStatus = self.store.import_book(sample_book())
        self.book_id: str = book["id"]
        self.store.claim_job()
        self.store.save_batch(self.book_id, 0, [np.ones(1, dtype="<f4").tobytes()] * book["total"])
        paragraphs: list[Paragraph] = self.store.chapter(self.book_id, 10)["paragraphs"]
        self.offset: int = paragraphs[-1]["start"] + paragraphs[-1]["text"].index("未读密信")
        self.boundary: Position = Position(10, self.offset)
        self.runtime: FakeRetrievalRuntime = FakeRetrievalRuntime()
        self.context: ReadingContext = ReadingContext(self.book_id, self.boundary, self.store, self.runtime)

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
