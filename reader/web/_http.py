# [Layer 4 · Web 接入层 · 内部实现] HTTP 服务与路由层。只依赖各底层模块和策略模块的对外接口，不直接触碰内部实现。
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import re
from typing import cast
from urllib.parse import urlsplit

from reader.library import BookStatus, IndexUnavailable, Position, ProgressLocked, Store, UnknownBook
from reader.llm import ModelRequestError, SettingsFile, request_model
from reader.retrieval import IndexWorker
from reader.strategies import Answerer, ConversationTurn, ReadingAnswerError, ReadingBoundary


LOG: logging.Logger = logging.getLogger(__name__)
STATIC: Path = Path(__file__).with_name("static")
ASSETS: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}
# 三个捕获组依次提供书籍 ID、操作名和章节号。书籍 ID 来自 EPUB 文件内容的哈希。
BOOK_ROUTE: re.Pattern[str] = re.compile(r"/api/books/([0-9a-f]{32})(?:/(status|cover|progress|retry|ask|chapters/([0-9]+)))?")
MAX_BOOK_BYTES: int = 128 * 1024 * 1024


class ReaderServer(ThreadingHTTPServer):
    """多线程 HTTP 服务容器（Layer 4）：在全部请求处理线程间共享书库、配置、索引线程与问答策略。"""

    def __init__(
        self,
        address: tuple[str, int],
        store: Store,
        settings: SettingsFile,
        worker: IndexWorker,
        answers: Answerer,
    ) -> None:
        super().__init__(address, Handler)
        self.store: Store = store  # 书库存储实例
        self.settings: SettingsFile = settings  # 模型设置文件管理器
        self.worker: IndexWorker = worker  # 后台向量索引线程控制器
        self.answers: Answerer = answers  # 当前启用的伴读策略实例


class Handler(BaseHTTPRequestHandler):
    """HTTP 请求处理器：负责本机 Host/Origin 安全校验、静态页与 API 路由分发、以及领域异常到状态码的映射。"""
    @property
    def reader_server(self) -> ReaderServer:
        return cast(ReaderServer, self.server)

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def log_message(self, format: str, *args: object) -> None:
        LOG.debug(format, *args)

    def _handle(self, method: str) -> None:
        try:
            # 服务绑定回环地址，额外核对 Host 和浏览器写请求的 Origin。
            host: str = self.headers.get("Host", "")
            port: int = self.reader_server.server_port
            if host not in {f"localhost:{port}", f"127.0.0.1:{port}"}:
                self._json(403, {"error": "请从本机地址打开书伴。"})
                return
            origin: str | None = self.headers.get("Origin")
            if method == "POST" and origin is not None and origin != f"http://{host}":
                self._json(403, {"error": "请求来源无效。"})
                return
            path: str = urlsplit(self.path).path
            if method == "GET":
                self._get(path)
            else:
                self._post(path)
        # 在 HTTP 边界统一把业务异常转成前端能读懂的 JSON 和状态码。
        except ValueError as error:
            self._json(400, {"error": str(error)})
        except UnknownBook as error:
            self._json(404, {"error": str(error)})
        except (IndexUnavailable, ProgressLocked) as error:
            self._json(409, {"error": str(error)})
        except ReadingAnswerError as error:
            self._json(502, error.payload)
        except ModelRequestError as error:
            self._json(502, {"error": str(error)})
        except (ConnectionError, TimeoutError):
            LOG.debug("Client disconnected")
        except Exception:
            LOG.exception("Request failed")
            self._json(500, {"error": "请求未能完成。请检查本地服务日志后重试。"})

    def _get(self, path: str) -> None:
        store: Store = self.reader_server.store
        if path in ASSETS:
            name: str
            mime: str
            name, mime = ASSETS[path]
            self._bytes(200, (STATIC / name).read_bytes(), f"{mime}; charset=utf-8")
            return
        if path == "/api/books":
            self._json(200, store.books())
            return
        if path == "/api/settings":
            self._json(200, self.reader_server.settings.public())
            return
        match: re.Match[str] | None = BOOK_ROUTE.fullmatch(path)
        if match:
            book_id: str
            operation: str | None
            chapter: str | None
            book_id, operation, chapter = match.groups()
            # 打开书时先取目录和书籍状态，切章时再单独加载该章正文。
            if operation is None:
                self._json(200, store.contents(book_id))
                return
            if operation == "status":
                self._json(200, store.book(book_id))
                return
            if operation == "cover":
                content: bytes
                content, mime = store.cover(book_id)
                self._bytes(200, content, mime, cache="private, max-age=3600")
                return
            if chapter is not None:
                self._json(200, store.chapter(book_id, int(chapter)))
                return
        self._json(404, {"error": "页面或接口不存在。"})

    def _post(self, path: str) -> None:
        store: Store = self.reader_server.store
        if path == "/api/books":
            if self.headers.get_content_type() != "application/epub+zip":
                raise ValueError("请选择 EPUB 文件。")
            book: BookStatus = store.import_book(self._read(MAX_BOOK_BYTES))
            # EPUB 已解析入库，向量随后在后台生成。前端用状态接口轮询进度。
            self.reader_server.worker.wake()
            self._json(201, book)
            return
        if path == "/api/settings":
            self._json(200, self.reader_server.settings.save(self._read_json()))
            return
        if path == "/api/settings/test":
            settings = self.reader_server.settings.preview(self._read_json())
            reply = request_model(settings, {"messages": [
                {"role": "system", "content": "这是连接测试。只回复 OK。"},
                {"role": "user", "content": "请确认连接。"},
            ]})
            content = reply.get("content")
            if not isinstance(content, str) or not content.strip():
                raise ModelRequestError("服务未返回文字，请检查模型设置。")
            self._json(200, {"ok": True})
            return
        match: re.Match[str] | None = BOOK_ROUTE.fullmatch(path)
        if match:
            book_id: str
            operation: str | None
            book_id, operation, _ = match.groups()
            if operation == "progress":
                # 前端发送的是章节编号和章内字符边界，Store 会核对是否落在正文范围内。
                data: dict[str, object] = self._read_json()
                chapter: object = data.get("chapter")
                offset: object = data.get("offset")
                if type(chapter) is not int or type(offset) is not int:
                    raise ValueError("阅读位置格式不正确。")
                self._json(200, store.mark(book_id, Position(chapter, offset)))
                return
            if operation == "retry":
                book = store.retry(book_id)
                self.reader_server.worker.wake()
                self._json(200, book)
                return
            if operation == "ask":
                body: dict[str, object] = self._read_json()
                question: object = body.get("question")
                if not isinstance(question, str) or not (1 <= len(question.strip()) <= 600):
                    raise ValueError("请输入 1 至 600 字的问题。")
                history: list[ConversationTurn] = self._parse_history(body.get("history"))
                expected = self._boundary(body["boundary"]) if "boundary" in body else None
                # 先占住这本书的已读位置，再进入 Ask。问答结束或抛异常时都会释放占用。
                # 因此 Ask 读到的边界在整轮模型调用期间有效，修改同书进度会收到 409。
                with store.hold_read_position(book_id):
                    if expected is not None:
                        current = store.book(book_id)
                        if (expected["chapter"], expected["offset"]) != (current["progress_chapter"], current["progress_offset"]):
                            self._json(409, {
                                "error": "已读位置已变化，请确认最新位置后重新提问。",
                                "code": "progress_changed",
                                "book": current,
                            })
                            return
                    self._json(200, self.reader_server.answers.ask(book_id, question.strip(), history))
                return
        self._json(404, {"error": "接口不存在。"})

    @staticmethod
    def _boundary(raw: object) -> ReadingBoundary:
        if not isinstance(raw, dict):
            raise ValueError("已读位置格式不正确。")
        chapter, offset = raw.get("chapter"), raw.get("offset")
        if type(chapter) is not int or type(offset) is not int or chapter < 0 or offset < 0:
            raise ValueError("已读位置格式不正确。")
        return {"chapter": chapter, "offset": offset}

    @staticmethod
    def _parse_history(raw: object) -> list[ConversationTurn]:
        if raw is None:
            return []
        if not isinstance(raw, list) or len(raw) > 50:
            raise ValueError("对话历史格式不正确。")
        turns: list[ConversationTurn] = []
        for item in raw:
            if not isinstance(item, dict):
                raise ValueError("对话历史格式不正确。")
            question: object = item.get("question")
            answer: object = item.get("answer")
            boundary: object = item.get("boundary")
            if (
                not isinstance(question, str)
                or not (1 <= len(question.strip()) <= 600)
                or not isinstance(answer, str)
                or not (1 <= len(answer.strip()) <= 20000)
                or not isinstance(boundary, dict)
            ):
                raise ValueError("对话历史格式不正确。")
            turns.append({
                "question": question.strip(),
                "answer": answer.strip(),
                "boundary": Handler._boundary(boundary),
            })
        return turns

    def _read(self, maximum: int) -> bytes:
        # 带体积和超时限制读取请求正文，上传中断时会发现实际字节数不足。
        length: int = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= maximum:
            raise ValueError("文件或请求超过大小限制，或内容为空。")
        self.connection.settimeout(30)
        content: bytes = self.rfile.read(length)
        if len(content) != length:
            raise ValueError("文件上传未完成。")
        return content

    def _read_json(self) -> dict[str, object]:
        if self.headers.get_content_type() != "application/json":
            raise ValueError("请求格式不正确。")
        data: object = json.loads(self._read(128 * 1024))
        if not isinstance(data, dict):
            raise ValueError("请求格式不正确。")
        return data

    def _json(self, status: int, data: Mapping[str, object] | list[BookStatus]) -> None:
        self._bytes(status, json.dumps(data).encode(), "application/json; charset=utf-8")

    def _bytes(self, status: int, data: bytes, mime: str, cache: str = "no-store") -> None:
        # 静态文件、图片和 JSON 都经这里写给浏览器，统一附带缓存策略和安全响应头。
        try:
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
            )
            self.end_headers()
            self.wfile.write(data)
        except ConnectionError:
            LOG.debug("Response dropped by client")
