"""OpenAI 兼容的 HTTP 适配器。"""
from ._client import Settings, request_model
from ._public import public_base_url

__all__ = ["Settings", "request_model", "public_base_url"]
