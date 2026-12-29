import unittest

import numpy as np
import numpy.typing as npt

from backend.engine.domain import Block
from backend.engine.retrieval import retrieve, retrieve_keywords, retrieve_vectors
from backend.engine.retrieval._search import terms
from tests.fixtures import FakeRetrievalRuntime


class VectorRuntimeStub(FakeRetrievalRuntime):
    def embed(self, texts: list[str]) -> npt.NDArray[np.float32]:
        self.queries.extend(texts)
        rows: list[list[float]] = []
        for text in texts:
            if "求救" in text or "暗号" in text:
                rows.append([1.0, 0.0])
            else:
                rows.append([0.2, 0.9])
        return np.asarray(rows, dtype="<f4")


class RetrievalSearchTest(unittest.TestCase):
    def _blocks(self) -> list[Block]:
        v_hit: bytes = np.asarray([1.0, 0.0], dtype="<f4").tobytes()
        v_other: bytes = np.asarray([0.0, 1.0], dtype="<f4").tobytes()
        return [
            Block(0, 0, 0, 20, "灯塔是父亲和沈岚约好的求救暗号。", v_hit),
            Block(1, 1, 0, 15, "信使在白石镇等了整整一天。", v_other),
            Block(2, 2, 0, 18, "北渡口是点亮灯塔后的会合地点。", v_other),
            Block(3, 3, 0, 12, "她从白石渡口登船。", v_other),
        ]

    def test_terms_tokenizes_cjk_unigrams_bigrams_and_latin(self) -> None:
        tokens: list[str] = list(terms("灯塔ABC-123"))
        self.assertEqual(tokens, ["灯", "塔", "灯塔", "abc", "123"])

    def test_retrieve_keywords_matches_whole_phrases_and_limits_top_six(self) -> None:
        blocks: list[Block] = self._blocks()
        selected, details = retrieve_keywords(["白石渡口"], blocks)
        self.assertEqual([b.chapter for b in selected], [3])
        self.assertEqual(len(details["keywords"]), 1)

        many: list[Block] = [
            Block(i, i, 0, 10, f"线索出现第 {i} 次")
            for i in range(10)
        ]
        selected_many, details_many = retrieve_keywords(["线索"], many)
        self.assertEqual(len(selected_many), 6)
        self.assertEqual(len(details_many["keywords"]), 10)

        selected_top2, _ = retrieve_keywords(["线索"], many, top_k=2)
        self.assertEqual(len(selected_top2), 2)

    def test_retrieve_vectors_orders_by_cosine_and_errors_without_vectors(self) -> None:
        runtime: VectorRuntimeStub = VectorRuntimeStub()
        selected, details = retrieve_vectors("灯塔暗号", self._blocks(), runtime)
        self.assertEqual(selected[0].chapter, 0)
        self.assertEqual(details["vector"][0]["rank"], 1)

        selected_top2, _ = retrieve_vectors("灯塔暗号", self._blocks(), runtime, top_k=2)
        self.assertEqual(len(selected_top2), 2)

        with self.assertRaises(RuntimeError):
            retrieve_vectors("灯塔", [Block(0, 0, 0, 5, "灯塔", None)], runtime)

    def test_retrieve_hybrid_fuses_and_reranks_with_trace(self) -> None:
        runtime: VectorRuntimeStub = VectorRuntimeStub()
        selected_bm25, trace_bm25 = retrieve("灯塔暗号", self._blocks(), runtime)
        self.assertIn("bm25", trace_bm25)
        self.assertIn("vector", trace_bm25)
        self.assertIn("reranked", trace_bm25)
        self.assertEqual(selected_bm25[0].chapter, 0)

        selected_kw, trace_kw = retrieve("求救暗号", self._blocks(), runtime, keywords=["白石渡口"], top_k=2)
        self.assertIn("keywords", trace_kw)
        self.assertEqual([item["chapter"] for item in trace_kw["keywords"]], [3])
        self.assertEqual(len(selected_kw), 2)
