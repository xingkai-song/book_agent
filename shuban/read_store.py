"""每个实例只允许查询一个问题的一份已读快照。"""
from django.db.models import F, Q
from django.db.models.functions import Substr
from reader.library import Block, Position
from .models import Chapter, Chunk


class ReadStore:
    def __init__(self, job, boundary):
        self.book_id = str(job.book_id)
        self.boundary = boundary
        self.rows = Chunk.objects.filter(job=job)

    def check(self, book_id, boundary):
        if boundary != self.boundary or self.book_id != book_id:
            raise ValueError("书籍或边界不符")

    def has_read_blocks(self, book_id, boundary):
        self.check(book_id, boundary)
        return self.rows.filter(Q(chapter__lt=boundary.chapter) |
                                Q(chapter=boundary.chapter, start__lt=boundary.offset)).exists()

    def complete_blocks(self, book_id, boundary, *, include_vectors=True):
        self.check(book_id, boundary)
        rows = self.rows.filter(Q(chapter__lt=boundary.chapter) |
                                Q(chapter=boundary.chapter, end__lte=boundary.offset)).order_by("number")
        if not include_vectors:
            rows = rows.defer("vector")
        return [Block(r.number, r.chapter, r.start, r.end, r.text,
                      bytes(r.vector) if include_vectors else None) for r in rows.iterator()]

    def partial_block(self, book_id, boundary):
        self.check(book_id, boundary)
        return self.partial

    @property
    def partial(self):
        b = self.boundary
        row = self.rows.filter(chapter=b.chapter, start__lt=b.offset, end__gt=b.offset).annotate(
            prefix=Substr("text", 1, b.offset - F("start"))).values("number", "start", "prefix").first()
        if row:
            return Block(row["number"], b.chapter, row["start"], b.offset, row["prefix"])

    def recent_blocks_by_chars(self, book_id, boundary, max_chars):
        self.check(book_id, boundary)
        partial = self.partial
        result = [partial] if partial else []
        total = len(partial.text) if partial else 0
        rows = self.rows.filter(Q(chapter__lt=boundary.chapter) |
                                Q(chapter=boundary.chapter, end__lte=boundary.offset))
        for row in rows.defer("vector").order_by("-number").iterator(chunk_size=16):
            if total >= max_chars:
                break
            result.append(Block(row.number, row.chapter, row.start, row.end, row.text))
            total += len(row.text)
        return result[::-1]

    def validate_read_blocks(self, book_id, boundary, blocks):
        self.check(book_id, boundary)
        for b in blocks:
            if (any(type(v) is not int or v < 0 for v in (b.id, b.chapter, b.start, b.end))
                    or b.start >= b.end or Position(b.chapter, b.end) > boundary
                    or not self.rows.filter(number=b.id, chapter=b.chapter, start__lte=b.start, end__gte=b.end).exists()):
                raise ValueError("问答证据超出已读范围。")
            text = Chapter.objects.filter(book_id=book_id, number=b.chapter).annotate(
                passage=Substr("text", b.start + 1, b.end - b.start)).values_list("passage", flat=True).get()
            if text != b.text:
                raise ValueError("问答证据与原文不符。")
