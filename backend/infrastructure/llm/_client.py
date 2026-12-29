# [Layer 1 · LLM 模块 · 内部实现] OpenAI 兼容 Chat Completions HTTP 请求客户端，禁止自动重定向以保护凭据。
from dataclasses import dataclass, field
from http.client import HTTPException, HTTPMessage
import json
from typing import IO, Any, cast
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from ._public import PublicHTTPSHandler, public_base_url
from backend.engine.ports import ModelMessage, ModelPayload, ModelRequestError


@dataclass(frozen=True)
class Settings:
    """服务端内部使用的完整模型配置（含明文 api_key）。"""

    base_url: str = "https://api.openai.com/v1"  # 模型服务 Base URL（远程强制 HTTPS，本机回环允许 HTTP）
    api_key: str = field(default="", repr=False)
    model: str = ""  # 模型名称 ID
    public_only: bool = False  # 用户自定义端点必须直接连接公网 HTTPS 服务。


class _NoRedirect(HTTPRedirectHandler):
    """禁用 HTTP 自动重定向：确保 Bearer 凭据只发给用户配置的目标 Base URL。"""

    def redirect_request(self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str) -> None:
        return None


def request_model(settings: Settings, payload: ModelPayload, *, usage: dict | None = None) -> ModelMessage:
    # 将消息列表和工具声明发给 OpenAI 兼容端点，每次取 choices[0].message。
    if not settings.api_key or not settings.model:
        raise ValueError("请先在设置中配置 API Key 和模型名。")
    if settings.public_only:
        base = public_base_url(settings.base_url)
        opener = build_opener(ProxyHandler({}), PublicHTTPSHandler(), _NoRedirect())
    else:
        base = settings.base_url
        opener = build_opener(_NoRedirect())
    request: Request = Request(
        base + "/chat/completions",
        data=json.dumps({**payload, "model": settings.model}).encode(),
        headers={"Authorization": f"Bearer {settings.api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(request, timeout=90) as response:
            result: Any = json.loads(response.read(4 * 1024 * 1024))
        if not isinstance(result, dict):
            raise ValueError("invalid model response")
        if usage is not None and isinstance(result.get("usage"), dict):
            usage.update(result["usage"])
        message: object = result["choices"][0]["message"]
        if not isinstance(message, dict):
            raise ValueError("invalid model message")
        return cast(ModelMessage, message)
    except HTTPError as error:
        raise ModelRequestError(f"模型服务返回 HTTP {error.code}。请检查模型设置与工具调用支持情况。") from error
    except (URLError, OSError, HTTPException) as error:
        raise ModelRequestError("连接模型服务失败或超时。请检查 Base URL 与网络。") from error
    except (ValueError, KeyError, IndexError, TypeError, RecursionError) as error:
        raise ModelRequestError("模型服务返回的回答格式无法解析。") from error
