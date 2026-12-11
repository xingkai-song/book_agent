# [Layer 1 · 书库模块 · 对外接口] 导出书籍存储、已读坐标、正文块类型与领域异常。
# 允许依赖：仅 Python 标准库。内部实现位于 _types.py / _epub.py / _store.py。
from ._store import Store
from ._types import (
    Block,
    BookContents,
    BookFormatError,
    BookStatus,
    ChapterBody,
    ChapterEntry,
    IndexState,
    IndexUnavailable,
    Paragraph,
    Position,
    ProgressLocked,
    UnknownBook,
)

__all__ = [
    "Block",
    "BookContents",
    "BookFormatError",
    "BookStatus",
    "ChapterBody",
    "ChapterEntry",
    "IndexState",
    "IndexUnavailable",
    "Paragraph",
    "Position",
    "ProgressLocked",
    "Store",
    "UnknownBook",
]
