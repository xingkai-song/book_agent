"""每个 Worker 只缓存 ready 索引的不可变完整块，缓存不能替代条目权限检查。"""
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from threading import Lock

from backend.engine.domain import Block, Position


@dataclass(frozen=True)
class Prefix:
    through: Position
    blocks: tuple[Block, ...]
    size: int


class PrefixCache:
    def __init__(self, capacity=32 * 1024 * 1024):
        self.capacity = capacity
        self.entries: OrderedDict[tuple, Prefix] = OrderedDict()
        self.size = 0
        self.lock = Lock()

    def read(self, key: tuple, boundary: Position, fetch: Callable[[int], Iterable[Block]]) -> list[Block]:
        with self.lock:
            previous = self.entries.get(key)
            if previous:
                self.entries.move_to_end(key)
        if previous and boundary <= previous.through:
            # 按章和终点裁切。禁止使用更晚读者的边界块或其向量。
            n = bisect_right(previous.blocks, boundary, key=lambda b: Position(b.chapter, b.end))
            return list(previous.blocks[:n])

        blocks = previous.blocks if previous else ()
        extra = tuple(fetch(blocks[-1].id if blocks else -1))
        size = (previous.size if previous else 256) + sum(
            256 + 4 * len(b.text) + len(b.vector or b"") for b in extra)
        if size <= self.capacity:
            with self.lock:
                if self.entries.get(key) is previous:
                    self.size += size - (previous.size if previous else 0)
                    self.entries[key] = Prefix(boundary, blocks + extra, size)
                    while self.size > self.capacity or len(self.entries) > 8:
                        self.size -= self.entries.popitem(last=False)[1].size
        return list(blocks + extra)


prefix_cache = PrefixCache()
