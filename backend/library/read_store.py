"""每个实例只允许查询一个问题的一份已读快照。"""
from functools import cached_property

from django.db import connection
from django.db.models import F, Q
from django.db.models.functions import Substr
from backend.engine.domain import Block, Position
from backend.library.block_cache import prefix_cache
from backend.library.models import Chapter, Chunk


class ReadStore:
    def __init__(self, job, boundary):
        self.book_id = str(job.book_id)
        self.boundary = boundary
        self.job = job
        self.rows = Chunk.objects.filter(job=job)

    def check(self, book_id, boundary):
        if boundary != self.boundary or self.book_id != book_id:
            raise ValueError("书籍或边界不符")

    def has_read_blocks(self, book_id, boundary):
        self.check(book_id, boundary)
        return self.rows.filter(Q(chapter__lt=boundary.chapter) |
                                Q(chapter=boundary.chapter, start__lt=boundary.offset)).exists()

    def complete_blocks(self, book_id, boundary, *, include_vectors=True) -> list[Block]:
        self.check(book_id, boundary)
        rows = self.rows.filter(Q(chapter__lt=boundary.chapter) |
                                Q(chapter=boundary.chapter, end__lte=boundary.offset)).order_by("number")
        def fetch(after):
            selected = rows.filter(number__gt=after)
            if not include_vectors:
                selected = selected.defer("vector")
            for r in selected.iterator():
                yield Block(r.number, r.chapter, r.start, r.end, r.text,
                            bytes(r.vector) if include_vectors else None)

        job = self.job
        if job.state != "ready" or not include_vectors:
            return list(fetch(-1))
        key = (self.rows.db, job.pk, job.created, job.book_id, job.version, job.dimension)
        return prefix_cache.read(key, boundary, fetch)

    def partial_block(self, book_id, boundary):
        self.check(book_id, boundary)
        return self.partial

    @cached_property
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
        if not blocks:
            return
        for b in blocks:
            if (any(type(v) is not int or not 0 <= v <= 2147483647 for v in (b.id, b.chapter, b.start, b.end))
                    or b.start >= b.end or Position(b.chapter, b.end) > boundary):
                raise ValueError("问答证据超出已读范围。")
        # 每批只查询一次，块坐标与原文章节双重核验。SQL 只返回已读切片。
        chunks = connection.ops.quote_name(Chunk._meta.db_table)
        chapters = connection.ops.quote_name(Chapter._meta.db_table)
        with connection.cursor() as cursor:
            cursor.execute(f"""
                SELECT substr(c.text, p.lo + 1, p.hi - p.lo)
                FROM unnest(%s::int[], %s::int[], %s::int[], %s::int[])
                     WITH ORDINALITY AS p(num, chapter, lo, hi, ord)
                JOIN {chunks} b ON b.job_id = %s AND b.number = p.num AND b.chapter = p.chapter
                    AND b.start <= p.lo AND b."end" >= p.hi
                JOIN {chapters} c ON c.book_id = %s AND c.number = p.chapter AND c.length >= p.hi
                ORDER BY p.ord
            """, [[b.id for b in blocks], [b.chapter for b in blocks], [b.start for b in blocks],
                  [b.end for b in blocks], self.job.pk, self.job.book_id])
            if [row[0] for row in cursor.fetchall()] != [b.text for b in blocks]:
                raise ValueError("问答证据与原文不符。")
