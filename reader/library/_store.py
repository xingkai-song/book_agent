# [Layer 1 · 书库模块 · 内部实现] 书架的 SQLite 存储。一份正文同时服务章节渲染、检索块取文和引用定位。
# 全部位置用从 0 开始的章节编号与章内 Unicode 字符偏移。
from collections import Counter
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from threading import Condition
from typing import cast

from ._epub import Book, parse_epub, split_chapter
from ._types import (
    Block, BookContents, BookFormatError, BookStatus, ChapterBody, ChapterEntry,
    Position, ProgressLocked, UnknownBook,
)


# books 存书籍元数据、已读位置与索引进度。chapters 存正文，blocks 只存位置和向量。
# 每个检索块用书籍 ID 与块号唯一定位，块号在一本书内按正文顺序递增。
# 改变正文筛选、切块规则或向量模型时递增。未记录版本的旧书按 v1 处理。
CURRENT_INDEX_VERSION = 2
SCHEMA: str = """
CREATE TABLE IF NOT EXISTS books (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL,
  cover BLOB, cover_type TEXT, chapter_count INTEGER NOT NULL,
  progress_chapter INTEGER NOT NULL DEFAULT 0,
  progress_offset INTEGER NOT NULL DEFAULT 0,
  progress_revision INTEGER NOT NULL DEFAULT 0,
  index_version INTEGER NOT NULL DEFAULT 1,
  total INTEGER NOT NULL, indexed INTEGER NOT NULL DEFAULT 0,
  index_state TEXT NOT NULL DEFAULT 'queued', index_error TEXT,
  imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS chapters (
  book_id TEXT NOT NULL REFERENCES books(id), number INTEGER NOT NULL,
  title TEXT NOT NULL, group_title TEXT NOT NULL, reference TEXT NOT NULL,
  text TEXT NOT NULL, paragraph_ranges TEXT NOT NULL,
  PRIMARY KEY (book_id, number)
);
CREATE TABLE IF NOT EXISTS blocks (
  book_id TEXT NOT NULL REFERENCES books(id), number INTEGER NOT NULL,
  chapter INTEGER NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
  vector BLOB,
  PRIMARY KEY (book_id, number),
  FOREIGN KEY (book_id, chapter) REFERENCES chapters(book_id, number)
);
CREATE INDEX IF NOT EXISTS book_block_chapter ON blocks(book_id, chapter, start);
"""

BOOK_FIELDS: str = """
id, title, author, chapter_count, cover_type IS NOT NULL AS has_cover,
progress_chapter, progress_offset, progress_revision, index_version, total, indexed, index_state, index_error
"""
# SQLite 的 substr 从 1 开始，传入 start + 1 后才和 Python 的 text[start:end] 对齐。
BLOCK_FIELDS: str = """
b.number, b.chapter, b.start, b.end, substr(c.text, b.start + 1, b.end - b.start)
"""
# 候选必须属于同一本书，且整块都读完。恰好在已读位置结束的块也算完整已读。
COMPLETE_BLOCKS: str = "b.book_id=? AND (b.chapter < ? OR (b.chapter = ? AND b.end <= ?))"


class Store:
    """书库 SQLite（WAL 模式）持久化与防剧透边界管家（Layer 1）。

    职责：
    1. 维护 books / chapters / blocks 三张表，章节正文为单一事实源，检索块动态切片读取；
    2. 按已读位置提供「完整已读检索块」和「截断至已读边界的最近原文块」；
    3. 通过条件锁与活跃问答计数器，保证同本书在问答期间的已读位置不可并发修改。
    """

    def __init__(self, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path: Path = root / "library.sqlite3"  # SQLite 数据库文件路径
        self._progress_changed: Condition = Condition()  # 协调进度写入与问答读边界占用的条件锁
        self._active_questions: Counter[str] = Counter()  # 每本书当前正在进行中的问答数量
        self._saving_positions: set[str] = set()  # 正在执行数据库进度更新的书籍 ID 集合
        with self.connect() as db:
            # WAL 便于请求线程读取时让后台提交索引。重启会重排未完成任务，已保存的批次继续有效。
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(books)")}
            if "index_version" not in columns:
                db.execute("ALTER TABLE books ADD COLUMN index_version INTEGER NOT NULL DEFAULT 1")
            if "progress_revision" not in columns:
                db.execute("ALTER TABLE books ADD COLUMN progress_revision INTEGER NOT NULL DEFAULT 0")
            # 旧索引可能含目录。允许继续阅读，但不能用旧块回答或续建旧任务。
            db.execute(
                "UPDATE books SET index_state='outdated', index_error=NULL WHERE index_version < ?",
                (CURRENT_INDEX_VERSION,),
            )
            db.execute("UPDATE books SET index_state = 'queued' WHERE index_state = 'building'")

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection]:
        # 各次操作打开自己的连接。with db 成功时提交事务，异常时回滚，随后关闭连接。
        db: sqlite3.Connection = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def import_book(self, data: bytes) -> BookStatus:
        # 当前版本的同一份 EPUB 直接复用，旧版本必须重新解析以应用新的正文筛选规则。
        book_id: str = sha256(data).hexdigest()[:32]
        with self.connect() as db:
            existing = db.execute("SELECT index_version FROM books WHERE id=?", (book_id,)).fetchone()
        if existing and existing["index_version"] >= CURRENT_INDEX_VERSION:
            return self.book(book_id)

        book: Book = parse_epub(data)
        chapters: list[tuple[str, int, str, str, str, str, str]] = []
        blocks: list[tuple[str, int, int, int, int]] = []
        chapter_texts: list[str] = []
        for number, chapter in enumerate(book.chapters):
            # 段落以单个换行连接，偏移也要为这个换行加 1。前端会用这些范围还原段落。
            spans: list[list[int]] = []
            offset: int = 0
            for paragraph in chapter.paragraphs:
                end: int = offset + len(paragraph)
                spans.append([offset, end])
                offset = end + 1
            text: str = "\n".join(chapter.paragraphs)
            chapter_texts.append(text)
            chapters.append((book_id, number, chapter.title, chapter.group, chapter.reference, text, json.dumps(spans)))
            if chapter.indexable:
                for start, end in split_chapter(text):
                    blocks.append((book_id, len(blocks), number, start, end))
        if not blocks and chapter_texts:
            for number, text in enumerate(chapter_texts):
                for start, end in split_chapter(text):
                    blocks.append((book_id, len(blocks), number, start, end))

        # 并发上传时只有首次插入或首次升级成功的请求写入块，读者的已读位置原样保留。
        with self.connect() as db:
            result: sqlite3.Cursor = db.execute(
                """INSERT OR IGNORE INTO books(id, title, author, cover, cover_type, chapter_count, total, index_version)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (book_id, book.title, book.author, book.cover, book.cover_type, len(chapters), len(blocks), CURRENT_INDEX_VERSION),
            )
            if result.rowcount:
                db.executemany("INSERT INTO chapters VALUES (?, ?, ?, ?, ?, ?, ?)", chapters)
            else:
                updated = db.execute(
                    """UPDATE books SET index_version=?, total=?, indexed=0, index_state='queued', index_error=NULL
                       WHERE id=? AND index_version < ?""",
                    (CURRENT_INDEX_VERSION, len(blocks), book_id, CURRENT_INDEX_VERSION),
                )
                if not updated.rowcount:
                    return self.book(book_id)
                originals = db.execute("SELECT text FROM chapters WHERE book_id=? ORDER BY number", (book_id,))
                if [row["text"] for row in originals] != chapter_texts:
                    raise BookFormatError("新旧正文坐标不一致，已保留原书和阅读进度。")
                db.execute("DELETE FROM blocks WHERE book_id=?", (book_id,))
            db.executemany("INSERT INTO blocks(book_id, number, chapter, start, end) VALUES (?, ?, ?, ?, ?)", blocks)
        return self.book(book_id)

    def books(self) -> list[BookStatus]:
        with self.connect() as db:
            return [
                cast(BookStatus, dict(row))
                for row in db.execute(f"SELECT {BOOK_FIELDS} FROM books ORDER BY imported_at DESC, rowid DESC")
            ]

    def book(self, book_id: str) -> BookStatus:
        with self.connect() as db:
            row: sqlite3.Row | None = db.execute(f"SELECT {BOOK_FIELDS} FROM books WHERE id = ?", (book_id,)).fetchone()
        if row is None:
            raise UnknownBook("这本书不存在。")
        return cast(BookStatus, dict(row))

    def contents(self, book_id: str) -> BookContents:
        # 打开书籍时目录只返回章号、标题、归组与字数。正文按章节单独加载。
        book: BookContents = cast(BookContents, self.book(book_id))
        with self.connect() as db:
            entries: sqlite3.Cursor = db.execute(
                "SELECT number, title, group_title, length(text) AS length FROM chapters WHERE book_id=? ORDER BY number",
                (book_id,),
            )
            book["chapters"] = [cast(ChapterEntry, dict(entry)) for entry in entries]
        return book

    def chapter(self, book_id: str, number: int) -> ChapterBody:
        with self.connect() as db:
            row: sqlite3.Row | None = db.execute("SELECT * FROM chapters WHERE book_id = ? AND number = ?", (book_id, number)).fetchone()
        if row is None:
            raise UnknownBook("这一章不存在。")
        # 前端收到每段文本和章内坐标，标记已读或高亮引用时都沿用这套坐标。
        ranges: list[list[int]] = json.loads(row["paragraph_ranges"])
        return {
            "number": number,
            "title": row["title"],
            "group_title": row["group_title"],
            "length": len(row["text"]),
            "paragraphs": [
                {"start": start, "end": end, "text": row["text"][start:end]} for start, end in ranges
            ],
        }

    def cover(self, book_id: str) -> tuple[bytes, str]:
        with self.connect() as db:
            row: sqlite3.Row | None = db.execute("SELECT cover, cover_type FROM books WHERE id=?", (book_id,)).fetchone()
        if row is None or row["cover"] is None:
            raise UnknownBook("封面不存在。")
        return row["cover"], row["cover_type"]

    @contextmanager
    def hold_read_position(self, book_id: str) -> Generator[None]:
        # 遇到正在保存的进度先等写入结束，再登记问答。多个并发问答共享同一已读位置。
        # 条件锁只保护登记，模型运行时可以继续读书或操作其他书。
        with self._progress_changed:
            self._progress_changed.wait_for(lambda: book_id not in self._saving_positions)
            self._active_questions[book_id] += 1
        try:
            yield
        finally:
            # 无论问答返回结果还是发生异常，都减少计数。最后一个问答退出后可再次修改进度。
            with self._progress_changed:
                self._active_questions[book_id] -= 1
                if not self._active_questions[book_id]:
                    del self._active_questions[book_id]

    def mark(self, book_id: str, position: Position) -> BookStatus:
        # 同一本书的写入要串行。如果已有问答持有位置，立即报冲突，让调用者等问答结束再提交。
        with self._progress_changed:
            self._progress_changed.wait_for(lambda: book_id not in self._saving_positions)
            if self._active_questions[book_id]:
                raise ProgressLocked("请等当前问答结束后再修改已读位置。")
            self._saving_positions.add(book_id)
        try:
            return self._mark(book_id, position)
        finally:
            with self._progress_changed:
                self._saving_positions.remove(book_id)
                self._progress_changed.notify_all()

    def _mark(self, book_id: str, position: Position) -> BookStatus:
        with self.connect() as db:
            # 一个事务内校验章节和偏移，再写新位置。前进和回退走的是同一个接口。
            db.execute("BEGIN IMMEDIATE")
            row: sqlite3.Row | None = db.execute(
                "SELECT length(text) AS length FROM chapters WHERE book_id=? AND number=?",
                (book_id, position.chapter),
            ).fetchone()
            if row is None or not 0 <= position.offset <= row["length"]:
                raise ValueError("已读位置超出正文。")
            db.execute(
                "UPDATE books SET progress_chapter=?, progress_offset=?, progress_revision=progress_revision+1 WHERE id=?",
                (position.chapter, position.offset, book_id),
            )
        return self.book(book_id)

    def claim_job(self) -> str | None:
        # 用写事务把「选择最早入队的书」和「状态改为 building」放在一起。
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row: sqlite3.Row | None = db.execute("SELECT id FROM books WHERE index_state='queued' ORDER BY imported_at, rowid LIMIT 1").fetchone()
            if row is None:
                return None
            db.execute("UPDATE books SET index_state='building', index_error=NULL WHERE id=?", (row["id"],))
            return row["id"]

    def index_batch(self, book_id: str, limit: int) -> list[sqlite3.Row]:
        # indexed 同时是成功保存的块数和下一批起始块号。从第 0 块开始，按顺序连续推进。
        with self.connect() as db:
            return db.execute(
                """SELECT b.number, substr(c.text, b.start + 1, b.end - b.start) AS text
                   FROM blocks b JOIN chapters c ON c.book_id=b.book_id AND c.number=b.chapter
                   WHERE b.book_id=? AND b.number >= (SELECT indexed FROM books WHERE id=?)
                   ORDER BY b.number LIMIT ?""",
                (book_id, book_id, limit),
            ).fetchall()

    def save_batch(self, book_id: str, first: int, vectors: list[bytes]) -> bool:
        # 拿到写事务后再确认本批紧接已保存进度，避免跳过或重复覆盖已经提交的块。
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            book: sqlite3.Row | None = db.execute("SELECT indexed, total, index_state FROM books WHERE id=?", (book_id,)).fetchone()
            if not vectors or book is None or book["index_state"] != "building" or book["indexed"] != first:
                raise RuntimeError("索引批次与已保存进度不一致。")
            indexed: int = first + len(vectors)
            if indexed > book["total"]:
                raise RuntimeError("索引批次超出书籍范围。")
            db.executemany(
                "UPDATE blocks SET vector=? WHERE book_id=? AND number=?",
                ((vector, book_id, first + i) for i, vector in enumerate(vectors)),
            )
            # 结果和计数一起提交。最后一批到达总块数时才向问答开放这本书。
            ready: bool = indexed == book["total"]
            db.execute(
                "UPDATE books SET indexed=?, index_state=? WHERE id=?",
                (indexed, "ready" if ready else "building", book_id),
            )
        return ready

    def fail_job(self, book_id: str, error: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE books SET index_state='failed', index_error=? WHERE id=?", (error, book_id))

    def retry(self, book_id: str) -> BookStatus:
        # 仅将失败任务重新排队，保留已提交的块与 indexed 计数。
        self.book(book_id)
        with self.connect() as db:
            db.execute("UPDATE books SET index_state='queued', index_error=NULL WHERE id=? AND index_state='failed'", (book_id,))
        return self.book(book_id)

    def has_complete_blocks(self, book_id: str, boundary: Position) -> bool:
        # 问答开场只需要知道是否可能搜到证据，先用同一条完整块条件做存在性查询。
        with self.connect() as db:
            return db.execute(
                f"SELECT 1 FROM blocks b WHERE {COMPLETE_BLOCKS} LIMIT 1",
                (book_id, boundary.chapter, boundary.chapter, boundary.offset),
            ).fetchone() is not None

    def has_read_blocks(self, book_id: str, boundary: Position) -> bool:
        # 只要存在起点落在已读位置之前的块（含当前章未读完半块），就视为已有可读原文。
        with self.connect() as db:
            return db.execute(
                "SELECT 1 FROM blocks b WHERE b.book_id=? AND (b.chapter < ? OR (b.chapter = ? AND b.start < ?)) LIMIT 1",
                (book_id, boundary.chapter, boundary.chapter, boundary.offset),
            ).fetchone() is not None

    def validate_read_blocks(self, book_id: str, boundary: Position, blocks: Sequence[Block]) -> None:
        """按块号核对出处和正文。先验证整批，防止错误工具把未读文字挂在合法坐标下。"""
        if not blocks:
            return
        with self.connect() as db:
            for block in blocks:
                if (
                    not isinstance(block, Block)
                    or any(type(n) is not int or n < 0 for n in (block.id, block.chapter, block.start, block.end))
                    or block.start >= block.end
                    or Position(block.chapter, block.end) > boundary
                    or not isinstance(block.text, str)
                    or len(block.text) != block.end - block.start
                ):
                    raise ValueError("问答证据超出已读范围或坐标无效。")
                row = db.execute(
                    """SELECT substr(c.text, ? + 1, ?) FROM blocks b JOIN chapters c
                       ON c.book_id=b.book_id AND c.number=b.chapter
                       WHERE b.book_id=? AND b.number=? AND b.chapter=? AND b.start<=? AND b.end>=?""",
                    (block.start, len(block.text), book_id, block.id, block.chapter, block.start, block.end),
                ).fetchone()
                if row is None or row[0] != block.text:
                    raise ValueError("问答证据与原文不一致。")

    def complete_blocks(self, book_id: str, boundary: Position, *, include_vectors: bool = True) -> list[Block]:
        fields: str = f"{BLOCK_FIELDS}, b.vector" if include_vectors else BLOCK_FIELDS
        with self.connect() as db:
            rows: sqlite3.Cursor = db.execute(
                f"""SELECT {fields} FROM blocks b JOIN chapters c
                    ON c.book_id=b.book_id AND c.number=b.chapter
                    WHERE {COMPLETE_BLOCKS}
                    ORDER BY b.number""",
                (book_id, boundary.chapter, boundary.chapter, boundary.offset),
            )
            return [Block(*row) for row in rows]

    def partial_block(self, book_id: str, boundary: Position) -> Block | None:
        # 仅当已读边界落在某个检索块内部时返回截断前缀，不携带整块预计算向量以防未读尾部泄漏。
        with self.connect() as db:
            row: sqlite3.Row | None = db.execute(
                f"""SELECT {BLOCK_FIELDS} FROM blocks b JOIN chapters c
                    ON c.book_id=b.book_id AND c.number=b.chapter
                    WHERE b.book_id=? AND b.chapter=? AND b.start < ? AND b.end > ?
                    LIMIT 1""",
                (book_id, boundary.chapter, boundary.offset, boundary.offset),
            ).fetchone()
        if row is None:
            return None
        number, chapter, start, _end, text = row
        return Block(number, chapter, start, boundary.offset, text[:boundary.offset - start], None)

    def recent_blocks(self, book_id: str, boundary: Position, count: int) -> list[Block]:
        # 倒序取离边界最近的 count 块。当前章只要求块的起点已读，允许边界落在块内部。
        with self.connect() as db:
            rows: list[sqlite3.Row] = db.execute(
                f"""SELECT {BLOCK_FIELDS}
                    FROM blocks b JOIN chapters c ON c.book_id=b.book_id AND c.number=b.chapter
                    WHERE b.book_id=? AND (b.chapter < ? OR (b.chapter = ? AND b.start < ?))
                    ORDER BY b.number DESC LIMIT ?""",
                (book_id, boundary.chapter, boundary.chapter, boundary.offset, count),
            ).fetchall()
        result: list[Block] = []
        for number, chapter, start, end, text in reversed(rows):
            # 还原阅读顺序，把当前章的块裁到已读边界，只把已读前缀交给调用方。
            # 例如块 [80, 150) 遇到 offset=120 时，仅返回 [80, 120)。
            end = min(end, boundary.offset) if chapter == boundary.chapter else end
            result.append(Block(number, chapter, start, end, text[:end - start]))
        return result

    def recent_blocks_by_chars(self, book_id: str, boundary: Position, max_chars: int) -> list[Block]:
        # 按整块边界从已读位置向前累计字符数，达到 max_chars 或触及书首为止（末块裁至已读边界）。
        if max_chars <= 0:
            return []
        selected: list[Block] = []
        total_chars: int = 0
        with self.connect() as db:
            rows: sqlite3.Cursor = db.execute(
                f"""SELECT {BLOCK_FIELDS}
                    FROM blocks b JOIN chapters c ON c.book_id=b.book_id AND c.number=b.chapter
                    WHERE b.book_id=? AND (b.chapter < ? OR (b.chapter = ? AND b.start < ?))
                    ORDER BY b.number DESC""",
                (book_id, boundary.chapter, boundary.chapter, boundary.offset),
            )
            for number, chapter, start, end, text in rows:
                end = min(end, boundary.offset) if chapter == boundary.chapter else end
                chunk_text: str = text[:end - start]
                selected.append(Block(number, chapter, start, end, chunk_text))
                total_chars += len(chunk_text)
                if total_chars >= max_chars:
                    break
        selected.reverse()
        return selected
