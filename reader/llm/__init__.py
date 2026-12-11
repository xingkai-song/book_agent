# [Layer 1 · LLM 模块 · 对外接口] 导出配置读写、OpenAI 兼容请求协议类型与客户端调用。
# 允许依赖：仅 Python 标准库 + python-dotenv。内部实现位于 _types.py / _settings.py / _client.py。
from ._client import request_model
from ._settings import API_KEY_ENV, SettingsFile
from ._types import (
    ModelMessage,
    ModelPayload,
    ModelRequestError,
    PublicSettings,
    Settings,
    ToolCall,
    ToolFunction,
    ToolSchema,
)

__all__ = [
    "API_KEY_ENV",
    "ModelMessage",
    "ModelPayload",
    "ModelRequestError",
    "PublicSettings",
    "Settings",
    "SettingsFile",
    "ToolCall",
    "ToolFunction",
    "ToolSchema",
    "request_model",
]
