from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from backend.application.indexing import commit_batch, prepare
from backend.infrastructure.queue.leases import LostLease, claim
from backend.models import Chunk, IndexJob
from backend.workers.indexing import index_once
from tests.support import ReaderTestCase


class IndexWorkerTests(ReaderTestCase):
    def test_resume_and_fencing(self):
        path = self.upload(self.alice)
        job = claim(IndexJob.objects.all(), "building")
        prepare(job)
        self.assertGreater(self.alice.get(path).json()["chapter_count"], 0)
        self.assertEqual(self.ask(path).status_code, 409)
        rows = list(Chunk.objects.order_by("number")[:2])
        commit_batch(job, rows, self.runtime.embed([r.text for r in rows]))
        IndexJob.objects.update(lease_until=timezone.now()-timedelta(seconds=1))
        self.runtime.queries.clear()
        index_once(self.runtime)
        self.assertEqual(len(self.runtime.queries), job.total-2)
        with self.assertRaises(LostLease):
            commit_batch(job, rows, self.runtime.embed([r.text for r in rows]))

    def test_worker_shutdown_requeues_only_after_committed_batch(self):
        from threading import Event
        stopping = Event()
        path = self.upload(self.alice)
        original = self.runtime.embed
        def stop(texts):
            stopping.set()
            return original(texts)
        with override_settings(INDEX_BATCH=2), patch.object(self.runtime, "embed", side_effect=stop):
            index_once(self.runtime, stopping=stopping)
        state = self.alice.get(path).json()
        self.assertEqual((state["indexed"], state["index_state"]), (2, "queued"))
        self.runtime.queries.clear()
        index_once(self.runtime)
        self.assertEqual(len(self.runtime.queries), state["total"]-2)
