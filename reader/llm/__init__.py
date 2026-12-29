"""仅支持 OpenAI 兼容 HTTP API。"""
from ._client import request_model
from ._public import public_base_url
from ._settings import API_KEY_ENV, SettingsFile
from ._types import (
    ModelMessage,
    ModelPayload,
    ModelRequestError,
    Provider,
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
    "Provider",
    "PublicSettings",
    "Settings",
    "SettingsFile",
    "ToolCall",
    "ToolFunction",
    "ToolSchema",
    "request_model",
    "public_base_url",
]
