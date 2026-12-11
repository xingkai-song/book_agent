# 共用测试夹具：内存 EPUB 构造、可确定行为的检索替身、Mock OpenAI 模型服务端与通用服务启动器。
from collections.abc import Callable, Generator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from threading import Thread
from typing import TypeVar
from zipfile import ZipFile

import numpy as np
import numpy.typing as npt

from reader.llm import ModelMessage, ModelPayload, ToolCall


ServerT = TypeVar("ServerT", bound=ThreadingHTTPServer)

# 1x1 透明 PNG（用于封面集成测试）
PNG_1X1: bytes = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00"
    b"\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def sample_book(title: str = "北渡口", *, with_cover: bool = False, author: str = "测试作者") -> bytes:
    # 构造标准 12 章 EPUB，将不同线索放在不同章节，供跨章搜索与防剧透测试使用。
    chapters: list[str] = [f"镇上的居民照常生活。今天是第 {i + 1} 天。" for i in range(12)]
    chapters[0] = "灯塔是父亲和沈岚约好的求救暗号。"
    chapters[1] = "信使在白石镇等了整整一天。"
    chapters[2] = "北渡口是点亮灯塔后的会合地点。"
    chapters[3] = "她从白石渡口登船。"
    chapters[8] = "追踪脚印的人说沈岚带着一张纸条离开。"
    chapters[10] = "沈岚收到纸条，上面写着灯塔。她随即朝北渡口改道。未读密信写着真凶。"
    chapters[11] = "下一章揭晓真凶。"
    data: BytesIO = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("META-INF/container.xml", '<container><rootfile full-path="book.opf"/></container>')
        manifest_items: list[str] = [
            f'<item id="c{i}" href="{i}.html" media-type="text/html"/>' for i in range(len(chapters))
        ]
        meta_extra: str = ""
        if with_cover:
            manifest_items.append('<item id="cover-img" href="cover.png" media-type="image/png" properties="cover-image"/>')
            archive.writestr("cover.png", PNG_1X1)
            meta_extra = '<meta name="cover" content="cover-img"/>'
        manifest: str = "".join(manifest_items)
        spine: str = "".join(f'<itemref idref="c{i}"/>' for i in range(len(chapters)))
        archive.writestr(
            "book.opf",
            f"<package><metadata><title>{title}</title><creator>{author}</creator>{meta_extra}</metadata>"
            f"<manifest>{manifest}</manifest><spine>{spine}</spine></package>",
        )
        for i, text in enumerate(chapters):
            archive.writestr(f"{i}.html", f"<html><body><h1>第 {i + 1} 章</h1><p>{text}</p></body></html>")
    return data.getvalue()


class FakeRetrievalRuntime:
    # 向量输出用确定的常量（或可配置的按文本映射），重排按预设线索提分。
    def __init__(self) -> None:
        self.queries: list[str] = []
        self.rerank_queries: list[str] = []
        self.embedding_width: int = 1

    def embed(self, texts: list[str]) -> npt.NDArray[np.float32]:
        self.queries.extend(texts)
        return np.ones((len(texts), self.embedding_width), dtype="<f4")

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        self.rerank_queries.append(query)
        clues: dict[str, str] = {"改道前的行踪": "追踪脚印", "灯塔暗号": "求救暗号", "北渡口的约定": "会合地点"}
        return [
            2.0 if clues.get(query, query) in passage else float(not any(clue in passage for clue in clues.values()))
            for passage in passages
        ]


def call_tool(call_id: str, name: str, arguments: dict[str, object]) -> ToolCall:
    return {
        "id": call_id, "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


def tool_turn(*calls: ToolCall) -> ModelMessage:
    return {"role": "assistant", "content": None, "tool_calls": list(calls), "reasoning_content": "mock reasoning"}


@contextmanager
def running(server: ServerT) -> Generator[ServerT]:
    with server:
        thread: Thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class MockModelState:
    def __init__(self) -> None:
        self.requests: list[ModelPayload] = []
        self.replies: list[ModelMessage | Callable[[ModelPayload], ModelMessage]] = []
        self.status_override: int | None = None


def start_mock_model_server(state: MockModelState) -> ThreadingHTTPServer:
    class ModelHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            length: int = int(self.headers.get("Content-Length") or 0)
            request: ModelPayload = json.loads(self.rfile.read(length))
            state.requests.append(request)
            if state.status_override is not None:
                self.send_error(state.status_override)
                return
            if self.path != "/v1/chat/completions" or not state.replies:
                self.send_error(400)
                return
            reply: ModelMessage | Callable[[ModelPayload], ModelMessage] = state.replies.pop(0)
            if callable(reply):
                reply = reply(request)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"choices": [{"message": reply}]}).encode())

    return ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
