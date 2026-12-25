# 检索与后台索引单元测试：分词、完整关键词、向量排序、混合 RRF+重排及 IndexWorker 生命周期。
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

import numpy as np
import numpy.typing as npt

from reader.library import Block, BookStatus, Store
from reader.retrieval import IndexWorker, ModelRuntime, retrieve, retrieve_keywords, retrieve_vectors
from reader.retrieval._search import terms
from tests.fixtures import FakeRetrievalRuntime, sample_book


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


class BrokenEmbedRuntime(FakeRetrievalRuntime):
    def embed(self, texts: list[str]) -> npt.NDArray[np.float32]:
        raise FileNotFoundError("找不到向量模型目录")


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


class IndexWorkerTest(unittest.TestCase):
    def test_sqlite_write_lock_does_not_stop_worker(self) -> None:
        store = Store(Path(self.enterContext(TemporaryDirectory())))
        book = store.import_book(sample_book())
        worker = IndexWorker(store, VectorRuntimeStub())
        self.addCleanup(worker.close)
        locked = Event()
        claim = store.claim_job
        connect = sqlite3.connect

        def observed_claim() -> str | None:
            try:
                return claim()
            except sqlite3.OperationalError:
                locked.set()
                raise

        with store.connect() as writer, patch.object(store, "claim_job", observed_claim):
            writer.execute("BEGIN IMMEDIATE")
            # 真实的 SQLite 写锁，仅缩短等待时间。
            with patch("sqlite3.connect", side_effect=lambda path, timeout: connect(path, timeout=0.01)):
                worker.start()
                self.assertTrue(locked.wait(2))
        worker.wake()
        self.wait_for_state(store, book["id"], "ready")
        self.assertTrue(worker.is_alive())

    def test_worker_resumes_at_first_uncommitted_batch(self) -> None:
        store = Store(Path(self.enterContext(TemporaryDirectory())))
        book = store.import_book(sample_book())
        worker = IndexWorker(store, VectorRuntimeStub(), batch_size=4)
        self.addCleanup(worker.close)
        save = store.save_batch
        starts: list[int] = []

        def interrupt_second_batch(book_id: str, first: int, vectors: list[bytes]) -> bool:
            starts.append(first)
            if len(starts) == 2:
                raise sqlite3.OperationalError("database is locked")
            return save(book_id, first, vectors)

        with patch.object(store, "save_batch", interrupt_second_batch):
            worker.start()
            self.wait_for_state(store, book["id"], "ready")
        self.assertEqual(starts, [0, 4, 4, 8])

    def test_worker_retries_recording_failure_before_next_job(self) -> None:
        store = Store(Path(self.enterContext(TemporaryDirectory())))
        books = [store.import_book(sample_book(title)) for title in ("一", "二")]
        worker = IndexWorker(store, BrokenEmbedRuntime())
        self.addCleanup(worker.close)
        fail = store.fail_job
        attempts = []

        def fail_once(book_id: str, error: str) -> None:
            attempts.append(book_id)
            if len(attempts) == 1:
                raise sqlite3.OperationalError("database is locked")
            fail(book_id, error)

        with patch.object(store, "fail_job", fail_once):
            worker.start()
            for book in books:
                self.wait_for_state(store, book["id"], "failed")
        self.assertEqual(attempts, [books[0]["id"], books[0]["id"], books[1]["id"]])
        self.assertTrue(worker.is_alive())

    def wait_for_state(self, store: Store, book_id: str, expected: str) -> None:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if store.book(book_id)["index_state"] == expected:
                return
            time.sleep(0.01)
        self.fail(f"未进入 {expected}，当前 {store.book(book_id)['index_state']}")

    def test_automatic_commit_size_accounts_for_device_and_other_books(self) -> None:
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            book = store.import_book(sample_book())
            gpu = ModelRuntime(Path(tmp), device="mps")
            self.assertEqual(IndexWorker(store, gpu)._batch_size(), 160)
            self.assertEqual(IndexWorker(store, ModelRuntime(Path(tmp), device="cpu"))._batch_size(), 16)
            self.assertEqual(IndexWorker(store, gpu, batch_size=7)._batch_size(), 7)
            store.claim_job()
            store.save_batch(book["id"], 0, [b"vector"] * book["total"])
            self.assertEqual(IndexWorker(store, gpu)._batch_size(), 32)

    def test_worker_indexes_in_batches_and_handles_missing_model_failure(self) -> None:
        with TemporaryDirectory() as tmp:
            store: Store = Store(Path(tmp))
            book: BookStatus = store.import_book(sample_book())
            worker: IndexWorker = IndexWorker(store, VectorRuntimeStub(), batch_size=5)
            worker.start()
            try:
                worker.wake()
                deadline: float = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    current: BookStatus = store.book(book["id"])
                    if current["index_state"] == "ready":
                        break
                    time.sleep(0.02)
                self.assertEqual(store.book(book["id"])["index_state"], "ready")
                self.assertEqual(store.book(book["id"])["indexed"], book["total"])
            finally:
                worker.close()

        with TemporaryDirectory() as tmp:
            store2: Store = Store(Path(tmp))
            book2: BookStatus = store2.import_book(sample_book("缺失模型"))
            worker2: IndexWorker = IndexWorker(store2, BrokenEmbedRuntime(), batch_size=5)
            worker2.start()
            try:
                worker2.wake()
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if store2.book(book2["id"])["index_state"] == "failed":
                        break
                    time.sleep(0.02)
                failed: BookStatus = store2.book(book2["id"])
                self.assertEqual(failed["index_state"], "failed")
                self.assertIn("找不到向量模型目录", failed["index_error"] or "")
            finally:
                worker2.close()
