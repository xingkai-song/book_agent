# [Layer 1 · 检索与索引模块 · 对外接口] 导出检索运行时、后台索引器与三类检索函数。
# 允许依赖：reader.library 对外接口（及按需懒加载 numpy / FlagEmbedding / torch）。内部实现位于 _runtime.py / _indexer.py / _search.py。
from ._indexer import IndexWorker
from ._runtime import Device, ModelRuntime, RetrievalRuntime
from ._search import RankedCandidate, SearchDetails, SearchResult, retrieve, retrieve_keywords, retrieve_vectors

__all__ = [
    "Device",
    "IndexWorker",
    "ModelRuntime",
    "RankedCandidate",
    "RetrievalRuntime",
    "SearchDetails",
    "SearchResult",
    "retrieve",
    "retrieve_keywords",
    "retrieve_vectors",
]
