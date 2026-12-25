# 书库对外类型与业务异常。内部实现见 _epub.py 与 _store.py。
from dataclasses import dataclass
from typing import Literal, TypeAlias, TypedDict


# 书籍向量索引状态：queued(排队待建) / building(后台编码中) / ready(可用于问答) / failed(建库失败) / outdated(需重新导入)
IndexState: TypeAlias = Literal["queued", "building", "ready", "failed", "outdated"]


class BookFormatError(ValueError):
    """EPUB 结构损坏、缺失正文或疑似受 DRM 加密保护时抛出的格式错误（HTTP 层映射为 400）。"""


class UnknownBook(LookupError):
    """请求的书籍 ID、章节号或封面不存在时抛出（HTTP 层映射为 404）。"""


class IndexUnavailable(RuntimeError):
    """书籍向量索引尚未就绪或建立失败时拦截问答请求（HTTP 层映射为 409）。"""


class ProgressLocked(RuntimeError):
    """同本书有伴读问答正在进行时，拒绝并发修改已读位置（HTTP 层映射为 409）。"""


class BookStatus(TypedDict):
    """书架与状态接口返回的书籍摘要视图（对应 books 表核心列）。"""

    id: str  # 书籍唯一 ID：原始 EPUB 字节的 SHA-256 前 32 位十六进制字符
    title: str  # 书名（metadata 中缺失时兜底为「未命名书籍」）
    author: str  # 作者名（可为空字符串）
    chapter_count: int  # 书籍拆分后的总章节数
    has_cover: int  # 是否存在可用封面图片：SQLite 返回的 0 或 1 整数（非布尔值）
    progress_chapter: int  # 当前「已读位置」所在章节索引（0-based，从 0 开始）
    progress_offset: int  # 当前「已读位置」在所在章节内的字符边界偏移（0-based Unicode 码点数，表示前 N 个字符已读）
    progress_revision: int  # 已读位置修改序号，跨标签页同步时丢弃迟到的旧状态
    index_version: int  # 生成这套检索块与向量时使用的规则版本
    total: int  # 全书切分出的检索块总数量
    indexed: int  # 已完成向量编码并落库的检索块数量（索引进度 = indexed / total）
    index_state: IndexState  # 当前向量索引所处状态
    index_error: str | None  # 仅当 index_state == "failed" 时记录失败提示，其余状态为 None


class ChapterEntry(TypedDict):
    """书籍目录中的单章元信息（不包含正文文本）。"""

    number: int  # 章节编号（0-based，按阅读顺序递增；前端展示时会转为 +1 节）
    title: str  # 章节标题（来自目录或正文首个 heading 兜底）
    group_title: str  # 所属上层目录分组标题（如「第一卷」；无分组时为空字符串）
    length: int  # 该章正文总字符数（Unicode 码点长度）


class BookContents(BookStatus):
    """打开某本书时返回的完整信息：在 BookStatus 基础上附带目录列表。"""

    chapters: list[ChapterEntry]  # 全书按顺序排列的章节目录


class Paragraph(TypedDict):
    """单章正文中一个段落及其章内字符坐标范围。"""

    start: int  # 段落起始字符偏移（含，0-based 章内 Unicode 偏移）
    end: int  # 段落结束字符偏移（不含，采用半开区间 [start, end)）
    text: str  # 该段落纯文本内容


class ChapterBody(ChapterEntry):
    """单章阅读接口返回的完整章节内容，供前端渲染正文和精确打标。"""

    paragraphs: list[Paragraph]  # 该章包含的所有段落及其章内坐标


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
