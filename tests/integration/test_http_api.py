# HTTP API 全量集成测试：静态资源与安全头、Host/Origin 校验、导入/封面/章节/状态/重试/设置/进度边界。
from http.client import HTTPConnection, HTTPResponse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from typing import Any

from reader.library import BookStatus, Store
from reader.llm import SettingsFile
from reader.retrieval import IndexWorker
from reader.strategies import create_strategy
from reader.web import ReaderServer
from tests.fixtures import FakeRetrievalRuntime, PNG_1X1, running, sample_book


class HttpApiIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root: Path = Path(self.enterContext(TemporaryDirectory()))
        self.store: Store = Store(self.root)
        self.settings: SettingsFile = SettingsFile(self.root, self.root / ".env")
        self.runtime: FakeRetrievalRuntime = FakeRetrievalRuntime()
        self.worker: IndexWorker = IndexWorker(self.store, self.runtime, batch_size=4)
        answers = create_strategy("base", self.store, self.settings, self.runtime)
        self.server: ReaderServer = self.enterContext(running(ReaderServer(
            ("127.0.0.1", 0), self.store, self.settings, self.worker, answers,
        )))
        self.worker.start()
        self.addCleanup(self.worker.close)

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn: HTTPConnection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp: HTTPResponse = conn.getresponse()
            raw: bytes = resp.read()
            hdrs: dict[str, str] = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, hdrs, raw
        finally:
            conn.close()

    def test_index_worker_health(self) -> None:
        status, _, raw = self._request("GET", "/api/health")
        self.assertEqual((status, json.loads(raw)), (200, {"index_worker_alive": True}))
        self.worker.close()
        status, _, raw = self._request("GET", "/api/health")
        self.assertEqual((status, json.loads(raw)), (503, {"index_worker_alive": False}))

    def test_static_assets_and_security_headers(self) -> None:
        for path, mime_prefix in (("/", "text/html"), ("/app.js", "text/javascript"), ("/style.css", "text/css")):
            status, headers, raw = self._request("GET", path)
            self.assertEqual(status, 200)
            self.assertTrue(headers["content-type"].startswith(mime_prefix))
            self.assertEqual(headers["x-content-type-options"], "nosniff")
            self.assertEqual(headers["referrer-policy"], "no-referrer")
            self.assertIn("default-src 'self'", headers["content-security-policy"])
            self.assertGreater(len(raw), 10)

    def test_host_and_origin_validation_blocks_foreign_requests(self) -> None:
        status, _, raw = self._request("GET", "/api/books", headers={"Host": "evil.example:8765"})
        self.assertEqual(status, 403)
        self.assertIn("error", json.loads(raw))

        status, _, raw = self._request(
            "POST", "/api/settings",
            body=b"{}",
            headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
        )
        self.assertEqual(status, 403)
        self.assertIn("error", json.loads(raw))

    def test_book_import_cover_chapters_polling_and_progress_flow(self) -> None:
        # 非 EPUB Content-Type 应拒绝
        status, _, _ = self._request(
            "POST", "/api/books", body=b"abc", headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(status, 400)

        # 上传真实内存 EPUB（含封面）
        epub: bytes = sample_book("海港记事", with_cover=True)
        status, _, raw = self._request(
            "POST", "/api/books", body=epub, headers={"Content-Type": "application/epub+zip"},
        )
        self.assertEqual(status, 201)
        created: BookStatus = json.loads(raw)
        book_id: str = created["id"]

        # 轮询等待后台 IndexWorker 完成建库
        deadline: float = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            status, _, raw = self._request("GET", f"/api/books/{book_id}/status")
            self.assertEqual(status, 200)
            if json.loads(raw)["index_state"] == "ready":
                break
            time.sleep(0.02)
        self.assertEqual(json.loads(raw)["index_state"], "ready")

        # 书架列表、封面、目录、章节
        status, _, raw = self._request("GET", "/api/books")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(raw)), 1)

        status, headers, raw = self._request("GET", f"/api/books/{book_id}/cover")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "image/png")
        self.assertEqual(raw, PNG_1X1)

        status, _, raw = self._request("GET", f"/api/books/{book_id}")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(raw)["chapters"]), 12)

        status, _, raw = self._request("GET", f"/api/books/{book_id}/chapters/0")
        self.assertEqual(status, 200)
        self.assertIn("求救暗号", json.loads(raw)["paragraphs"][-1]["text"])

        # 标记已读位置与非法偏移校验
        status, _, _ = self._request(
            "POST", f"/api/books/{book_id}/progress",
            body=json.dumps({"chapter": 0, "offset": True}).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)

        status, _, raw = self._request(
            "POST", f"/api/books/{book_id}/progress",
            body=json.dumps({"chapter": 2, "offset": 3}).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["progress_chapter"], 2)

        # 提问空字符串校验、非法 history 校验与未知路径 404
        status, _, _ = self._request(
            "POST", f"/api/books/{book_id}/ask",
            body=json.dumps({"question": "   "}).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)
        for bad_history in (
            "not-a-list",
            [{"question": "q", "answer": "a", "boundary": {"chapter": 0, "offset": True}}],
            [{"question": " ", "answer": "a", "boundary": {"chapter": 0, "offset": 1}}],
            [{"question": "q", "answer": "a", "boundary": {"chapter": -1, "offset": 0}}],
        ):
            status, _, _ = self._request(
                "POST", f"/api/books/{book_id}/ask",
                body=json.dumps({"question": "测试问题", "history": bad_history}).encode(),
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(status, 400)
        self.assertEqual(self._request("GET", "/api/unknown")[0], 404)

    def test_retry_failed_index_and_settings_endpoints(self) -> None:
        book_id: str = self.store.import_book(sample_book("重试测试"))["id"]
        self.store.claim_job()
        self.store.fail_job(book_id, "模拟失败")
        status, _, raw = self._request(
            "POST", f"/api/books/{book_id}/retry",
            body=b"{}", headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertIn(json.loads(raw)["index_state"], {"queued", "building", "ready"})

        status, _, raw = self._request(
            "POST", "/api/settings",
            body=json.dumps({
                "base_url": "https://api.example.com/v1",
                "model": "gpt-demo",
                "api_key": "k-secret",
                "clear_key": False,
            }).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["has_api_key"])

        status, _, raw = self._request("GET", "/api/settings")
        self.assertEqual(status, 200)
        loaded: dict[str, Any] = json.loads(raw)
        self.assertNotIn("api_key", loaded)
        self.assertNotIn("recent_count", loaded)
        self.assertTrue(loaded["has_api_key"])
