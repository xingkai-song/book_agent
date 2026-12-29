"""引擎依赖的只读访问与推理协议。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from ._read_store import ReadStore
from ._messages import ModelMessage, ModelPayload, ModelRequestError, ToolCall, ToolFunction, ToolSchema

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray


class RetrievalRuntime(Protocol):
    """本地检索模型运行时协议（Layer 1）：解耦检索算法/索引线程与真实 BGE 权重或测试替身。"""

    def embed(self, texts: list[str], /) -> NDArray[np.float32]: ...
    def rerank(self, question: str, passages: list[str], /) -> list[float]: ...


__all__ = [
    "ReadStore", "RetrievalRuntime", "ModelMessage", "ModelPayload",
    "ModelRequestError", "ToolCall", "ToolFunction", "ToolSchema",
]
