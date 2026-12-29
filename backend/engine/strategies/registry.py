"""策略版本覆盖编排、提示词和调用次序。改变任一项都需新版本。"""
from collections.abc import Callable
from dataclasses import dataclass

from ._contract import Answerer
from .base import BaseStrategy


@dataclass(frozen=True)
class Strategy:
    factory: Callable[..., Answerer]
    purposes: tuple[str, ...]


# 只允许部署方注册，HTTP 请求不能指定任意实现或增加预算。
STRATEGIES: dict[tuple[str, int], Strategy] = {
    ("base", 1): Strategy(BaseStrategy, ("answer",)),
}
