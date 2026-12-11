# [Layer 3 · 伴读策略模块 · 对外接口] 导出问答契约、多轮历史过滤与策略工厂函数。
# 允许依赖：reader.library、reader.retrieval、reader.llm、reader.tools 对外接口。内部契约与注册表位于 _contract.py / _registry.py。
from ._contract import (
    MAX_HISTORY_TURNS,
    Answerer,
    ConversationTurn,
    ReadingAnswerError,
    ReadingBoundary,
    ReadingErrorPayload,
    ReadingResult,
    StrategyName,
    filter_safe_history,
)
from ._registry import available_strategies, create_strategy
from .base import BaseStrategy

__all__ = [
    "Answerer",
    "BaseStrategy",
    "ConversationTurn",
    "MAX_HISTORY_TURNS",
    "ReadingAnswerError",
    "ReadingBoundary",
    "ReadingErrorPayload",
    "ReadingResult",
    "StrategyName",
    "available_strategies",
    "create_strategy",
    "filter_safe_history",
]
