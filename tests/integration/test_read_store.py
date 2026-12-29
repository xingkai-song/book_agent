from dataclasses import replace

from django.db import connection
from django.test.utils import CaptureQueriesContext

from backend.engine.domain import Position
from backend.library.models import IndexJob
from backend.library.read_store import ReadStore
from tests.support import ReaderTestCase


class ReadStoreTests(ReaderTestCase):
    def test_warm_prefix_does_not_expose_future_text(self):
        self.ready()
        job = IndexJob.objects.get()
        book = str(job.book_id)
        end = Position(10, 5)
        start = Position(1, 3)
        full = ReadStore(job, end).complete_blocks(book, end)
        store = ReadStore(job, start)
        with self.assertNumQueries(0):
            early = store.complete_blocks(book, start)
        self.assertLess(len(early), len(full))
        self.assertEqual(early, [b for b in full if Position(b.chapter, b.end) <= start])
        partial = store.partial_block(book, start)
        self.assertIsNotNone(partial)
        assert partial
        self.assertIsNone(partial.vector)
        self.assertEqual(len(partial.text), start.offset - partial.start)
        with self.assertRaises(ValueError):
            store.validate_read_blocks(book, start, full)

    def test_one_query_per_batch_keeps_both_checks(self):
        self.ready()
        job = IndexJob.objects.get()
        book, bound = str(job.book_id), Position(10, 5)
        store = ReadStore(job, bound)
        blocks = store.complete_blocks(book, bound)
        self.assertGreater(len(blocks), 3)
        with self.assertNumQueries(1):
            store.validate_read_blocks(book, bound, blocks[::-1] + blocks[:1])
        for bad in (replace(blocks[0], id=99999), replace(blocks[0], text="伪造")):
            with self.assertRaises(ValueError):
                store.validate_read_blocks(book, bound, [*blocks, bad])

    def test_query_count_does_not_grow_per_evidence(self):
        path = self.ready()
        self.mark(self.alice, path, 1, 10, 5)
        self.ask(path, progress_revision=2)
        with CaptureQueriesContext(connection) as sql:
            self.run_answer()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(sum("WITH ORDINALITY" in q["sql"] for q in sql), 3)
        self.assertLess(len(sql), 70)
