from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class Position:
    """全书统一的字符级阅读坐标（按先 chapter 后 offset 的字典序可跨章比较）。"""

    chapter: int  # 章节编号（0-based）
    offset: int  # 章节内字符边界偏移（0-based；offset=3 表示该章前 3 个字符已读）


@dataclass(frozen=True)
class Block:
    """同一章节内的连续检索块（用于检索排序、向量存储及最近已读原文读取）。"""

    id: int  # 全书检索块编号（0-based，跨章连续递增；返回前端的 Evidence.block 会转为 +1）
    chapter: int  # 所属章节编号（0-based）
    start: int  # 块起点在所属章节中的字符偏移（含，[start, end)）
    end: int  # 块终点在所属章节中的字符偏移（不含；若为当前章被截断的最近块，则为已读 offset）
    text: str  # 块内正文（对完整块是整块原文；对最近块可能是截断到已读边界的前缀）
    vector: bytes | None = None  # 归一化后的小端 float32（<f4）稠密向量字节；未请求向量或不需要时为 None
