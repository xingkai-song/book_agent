# [Layer 1 · 检索与索引模块 · 内部实现] 本地检索模型运行时。问答时编码查询并按需重排，后台索引编码正文块。
from __future__ import annotations

import os
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeAlias

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray
    from FlagEmbedding import BGEM3FlagModel, FlagReranker


# 本地推理运行设备：Apple Silicon GPU (mps) 或通用处理器 (cpu)
Device: TypeAlias = Literal["cpu", "mps"]


class RetrievalRuntime(Protocol):
    """本地检索模型运行时协议（Layer 1）：解耦检索算法/索引线程与真实 BGE 权重或测试替身。"""

    def embed(self, texts: list[str], /) -> NDArray[np.float32]: ...
    def rerank(self, question: str, passages: list[str], /) -> list[float]: ...


class ModelRuntime:
    """本地 BGE 模型运行时（懒加载 bge-m3 向量模型与 bge-reranker-v2-m3 重排模型，离线运行）。"""

    def __init__(self, root: Path, device: Device | None = None) -> None:
        self.root: Path = root  # 存放本地模型子目录(bge-m3 / bge-reranker-v2-m3)的根目录
        self.device: Device | None = device  # 指定推理设备；为 None 时自动优先使用 mps
        self._embedder: BGEM3FlagModel | None = None  # 懒加载后的向量编码模型实例
        self._reranker: FlagReranker | None = None  # 懒加载后的交叉编码重排模型实例
        # 后台索引和 HTTP 问答可能同时请求本地模型。共享锁串行化模型加载与推理。
        self._lock: Lock = Lock()

    def _device(self) -> Device:
        if self.device is not None:
            return self.device
        import torch

        return "mps" if torch.backends.mps.is_available() else "cpu"

    def embed(self, texts: list[str]) -> NDArray[np.float32]:
        import numpy as np

        with self._lock:
            if self._embedder is None:
                # 首次需要向量时再加载磁盘权重，离线模式下使用已经准备好的模型目录。
                os.environ["HF_HUB_OFFLINE"] = "1"
                os.environ["TRANSFORMERS_OFFLINE"] = "1"
                from FlagEmbedding import BGEM3FlagModel

                path: Path = self.root / "bge-m3"
                if not path.is_dir():
                    raise FileNotFoundError(f"找不到向量模型目录 {path}")
                device: Device = self._device()
                self._embedder = BGEM3FlagModel(
                    str(path), normalize_embeddings=True, use_fp16=device != "cpu",
                    devices=device, batch_size=16, passage_max_length=768,
                )
            # 同一编码器处理正文和查询。后续向量检索使用归一化后的稠密向量。
            dense: object = self._embedder.encode(texts, max_length=768)["dense_vecs"]
        # 统一为小端 float32，Worker 转成 bytes 保存，retrieval 用相同格式解码。
        result: NDArray[np.float32] = np.asarray(dense, dtype="<f4")
        if result.ndim != 2 or len(result) != len(texts) or not np.isfinite(result).all():
            raise RuntimeError("向量模型返回了无效结果。")
        return result

    def rerank(self, question: str, passages: list[str]) -> list[float]:
        import numpy as np

        with self._lock:
            if self._reranker is None:
                os.environ["HF_HUB_OFFLINE"] = "1"
                os.environ["TRANSFORMERS_OFFLINE"] = "1"
                from FlagEmbedding import FlagReranker

                path: Path = self.root / "bge-reranker-v2-m3"
                if not path.is_dir():
                    raise FileNotFoundError(f"找不到重排模型目录 {path}")
                device: Device = self._device()
                self._reranker = FlagReranker(
                    str(path), use_fp16=device != "cpu", devices=device,
                    batch_size=8, query_max_length=192, max_length=768,
                )
            # 重排逐对读取「查询、候选原文」，输出相关性分数。只有混合路径需要这些分数。
            result: list[float] | NDArray[Any] | None = self._reranker.compute_score(
                [(question, passage) for passage in passages], normalize=True,
            )
        if result is not None:
            scores: list[float] = np.atleast_1d(result).tolist()
            if len(scores) == len(passages) and np.isfinite(scores).all():
                return scores
        raise RuntimeError("重排模型返回了无效结果。")
