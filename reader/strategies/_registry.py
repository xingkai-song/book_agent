# [Layer 3 · 伴读策略模块 · 内部注册表] 按名称枚举和构造问答策略实例。
from collections.abc import Callable

from reader.library import Store
from reader.llm import SettingsFile
from reader.retrieval import RetrievalRuntime

from ._contract import Answerer, StrategyName
from .base import BaseStrategy


StrategyFactory = Callable[[Store, SettingsFile, RetrievalRuntime], Answerer]

STRATEGIES: dict[StrategyName, StrategyFactory] = {
    "base": BaseStrategy,
}


def available_strategies() -> tuple[StrategyName, ...]:
    return tuple(STRATEGIES)


def create_strategy(
    name: StrategyName,
    store: Store,
    settings: SettingsFile,
    runtime: RetrievalRuntime,
) -> Answerer:
    factory: StrategyFactory | None = STRATEGIES.get(name)
    if factory is None:
        raise ValueError(f"未知的伴读策略: {name}")
    return factory(store, settings, runtime)
