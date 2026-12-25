# [Layer 5 · Web 接入层 · 对外接口] 导出 HTTP 服务类，静态资源位于 static/。
# 允许依赖：reader.library、reader.retrieval、reader.llm、reader.application、reader.strategies 对外接口（不直接依赖 reader.tools）。
from ._http import ReaderServer

__all__ = ["ReaderServer"]
