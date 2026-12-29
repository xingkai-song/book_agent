import unittest

import numpy as np

from backend.infrastructure.inference.scheduler import Scheduler


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.batches = []
        self.scheduler = Scheduler(self)

    def embed(self, texts):
        self.batches.append(texts)
        return np.array([[len(t)] for t in texts])

    def rerank(self, question, texts):
        return [0.5] * len(texts)

    def test_merge_splits_by_request_and_priority(self):
        a = self.scheduler.enqueue("/embed", {"texts": ["a", "bb"]})
        b = self.scheduler.enqueue("/embed", {"texts": ["ccc"]})
        c = self.scheduler.enqueue("/embed", {"texts": ["d"], "background": True})
        self.scheduler.run_once()
        self.assertEqual(a.future.result(0), [[1], [2]])
        self.assertEqual(b.future.result(0), [[3]])
        self.assertFalse(c.future.done())
        self.assertEqual(self.batches, [["a", "bb", "ccc"]])

    def test_background_job_gets_fifth_batch(self):
        job = self.scheduler.enqueue("/embed", {"texts": ["a"], "background": True})
        online = [self.scheduler.enqueue("/rerank", {"texts": ["a"], "question": "q"}) for _ in range(6)]
        for _ in range(5):
            self.scheduler.run_once()
        self.assertTrue(job.future.done())
        self.assertEqual([j.future.done() for j in online], [True] * 4 + [False] * 2)

    def test_expired_job_releases_slot_and_never_runs(self):
        for _ in range(65):
            with self.assertRaises(TimeoutError):
                self.scheduler.submit("/embed", {"texts": ["expired"]}, timeout=0)
        self.scheduler.enqueue("/embed", {"texts": ["live"]})
        self.scheduler.run_once()
        self.assertEqual(self.batches, [["live"]])
