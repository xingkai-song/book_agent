from collections.abc import Sequence
from dataclasses import dataclass

from reader.library import BookStatus, IndexUnavailable, Position, Store
from reader.strategies import (
    Answerer, ConversationTurn, ReadingAnswerError, ReadingBoundary, ReadingResult, filter_safe_history,
)

from ._validation import validate_payload


class ProgressChanged(Exception):
    def __init__(self, book: BookStatus) -> None:
        super().__init__("已读位置已变化，请确认最新位置后重新提问。")
        self.book = book


@dataclass
class ReadingService:
    store: Store
    strategy: Answerer

    def ask(
        self, book_id: str, question: str, history: Sequence[ConversationTurn] = (),
        *, expected: ReadingBoundary | None = None,
    ) -> ReadingResult:
        # 每轮只读一次快照。锁覆盖取证、生成和结果校验，网络写回无需占用已读位置。
        with self.store.hold_read_position(book_id):
            book = self.store.book(book_id)
            boundary = Position(book["progress_chapter"], book["progress_offset"])
            if expected is not None and Position(expected["chapter"], expected["offset"]) != boundary:
                raise ProgressChanged(book)
            if book["index_state"] == "outdated":
                raise IndexUnavailable("索引需要更新，请在书架重新上传同一份 EPUB。")
            if book["index_state"] != "ready":
                raise IndexUnavailable("向量索引建立失败，请先重试。" if book["index_state"] == "failed" else "正在建立索引")

            safe = filter_safe_history(history, boundary)
            try:
                result = self.strategy.ask(book_id, question, safe, boundary=boundary)
            except ReadingAnswerError as error:
                # 失败轨迹也会返回前端，不能携带越界证据。
                validate_payload(self.store, book_id, boundary, error.payload, failed=True)
                raise
            validate_payload(self.store, book_id, boundary, result)
            return result
