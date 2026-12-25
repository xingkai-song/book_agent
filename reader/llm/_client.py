# [Layer 1 · LLM 模块 · 内部实现] OpenAI 兼容 Chat Completions HTTP 请求客户端，禁止自动重定向以保护凭据。
from http.client import HTTPMessage
import json
from typing import IO, Any, cast
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ._sdk import request_sdk
from ._types import ModelMessage, ModelPayload, ModelRequestError, Settings


class _NoRedirect(HTTPRedirectHandler):
    """禁用 HTTP 自动重定向：确保 Bearer 凭据只发给用户配置的目标 Base URL。"""

    def redirect_request(self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str) -> None:
        return None


def request_model(settings: Settings, payload: ModelPayload) -> ModelMessage:
    if settings.provider in ("codex", "antigravity"):
        return request_sdk(settings, payload)
    # 将消息列表和工具声明发给 OpenAI 兼容端点，每次取 choices[0].message。
    if not settings.api_key or not settings.model:
        raise ValueError("请先在设置中配置 API Key 和模型名。")
    request: Request = Request(
        settings.base_url + "/chat/completions",
        data=json.dumps({**payload, "model": settings.model}).encode(),
        headers={"Authorization": f"Bearer {settings.api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=90) as response:
            result: Any = json.load(response)
        message: object = result["choices"][0]["message"]
        if not isinstance(message, dict):
            raise ValueError("invalid model message")
        return cast(ModelMessage, message)
    except HTTPError as error:
        raise ModelRequestError(f"模型服务返回 HTTP {error.code}。请检查模型设置与工具调用支持情况。") from error
    except (URLError, TimeoutError) as error:
        raise ModelRequestError("连接模型服务失败或超时。请检查 Base URL 与网络。") from error
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise ModelRequestError("模型服务返回的回答格式无法解析。") from error
