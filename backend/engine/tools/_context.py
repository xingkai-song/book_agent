# [Layer 2 · 伴读工具模块 · 内部实现] 单次问答的已读范围上下文。向所有可插拔工具提供统一的已读块查询（含未读完半块）与单问缓存。
from backend.engine.domain import Block, Position
from backend.engine.ports import ReadStore, RetrievalRuntime


class ReadingContext:
    """单次问答的工具执行上下文（Layer 2）。

    封装固定好的书号、已读边界、ReadStore 与 RetrievalRuntime，并在单次问答内缓存已读范围块，
    使任何可插拔工具都只能安全地读取已读范围内的原文（包含边界所在块的截断前缀）。
    """

    def __init__(self, book_id: str, boundary: Position, store: ReadStore, runtime: RetrievalRuntime) -> None:
        self.book_id: str = book_id  # 当前提问书籍的内部编号
        self.boundary: Position = boundary  # 本轮问答锁定的「已读位置」上限，整轮不可变
        self.store: ReadStore = store  # 书库存储，用于按边界查询已读块、半块或最近原文
        self.runtime: RetrievalRuntime = runtime  # 本地检索模型运行时（向量编码与重排）
        self._blocks_cache: dict[bool, list[Block]] = {}  # 单次问答级块缓存：key 为是否加载向量字节 (include_vectors)

    def has_read_text(self) -> bool:
        return self.store.has_read_blocks(self.book_id, self.boundary)

    def read_blocks(self, *, include_vectors: bool = True) -> list[Block]:
        # 完整已读块复用持久化索引；若已读位置落在某块内部，将截断后的已读前缀一并纳入检索候选。
        if include_vectors not in self._blocks_cache:
            blocks: list[Block] = list(
                self.store.complete_blocks(self.book_id, self.boundary, include_vectors=include_vectors)
            )
            partial: Block | None = self.store.partial_block(self.book_id, self.boundary)
            if partial is not None:
                if include_vectors:
                    # 仅对已读前缀实时编码向量，绝不读取跨边界块的预计算整块向量，消除半块未读尾部泄漏。
                    vector_bytes: bytes = self.runtime.embed([partial.text])[0].astype("<f4", copy=False).tobytes()
                    partial = Block(
                        partial.id, partial.chapter, partial.start, partial.end,
                        partial.text, vector_bytes,
                    )
                blocks.append(partial)
            self._blocks_cache[include_vectors] = blocks
        return self._blocks_cache[include_vectors]

    def recent_blocks(self, max_chars: int) -> list[Block]:
        return self.store.recent_blocks_by_chars(self.book_id, self.boundary, max_chars)
