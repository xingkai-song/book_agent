from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.db import connections
from django.test import Client
from django.utils import timezone

from backend.application.model_calls import begin_call
from backend.application.recovery import recover
from backend.infrastructure.queue.leases import LostLease, claim
from backend.models import Conversation, Limits, Turn, Usage
from backend.workers.indexing import index_once
from backend.workers.qa import answer_once
from tests.support import ReaderTestCase


class QuestionLifecycleTests(ReaderTestCase):
    def test_idempotence_boundary_and_rewind(self):
        path = self.ready()
        request_id = str(uuid4())
        resp = self.ask(path, request_id=request_id).json()
        self.assertEqual(resp, self.ask(path, request_id=request_id).json())
        self.assertEqual(self.ask(path, request_id=request_id, question="不同").status_code, 409)
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(Usage.objects.count(), 1)
        convo = resp["conversation_id"]
        self.assertEqual(self.ask(path, conversation_id=convo).status_code, 409)
        q = "/api/questions/" + resp["id"]
        self.assertEqual(self.bob.get(q).status_code, 404)
        self.runtime.queries.clear()
        self.run_answer()
        output = self.alice.get(q).json()
        self.assertEqual(output["state"], "completed", output)
        self.assertEqual(Usage.objects.get().debit, 50)
        self.assertEqual(self.calls[0][0], "platform-secret")
        prefix = self.alice.get(path+"/chapters/1").json()["paragraphs"][0]["text"][:3]
        self.assertIn(prefix, self.runtime.queries)
        self.assertNotIn("整整一天", self.calls[0][1][-1]["content"])
        self.ask(path, conversation_id=convo)
        self.run_answer()
        self.assertEqual(len(self.calls[1][1]), 4)
        self.mark(self.alice, path, 1, 0, 1)
        self.mark(self.alice, path, 2, 1, 4)
        self.assertEqual(self.alice.get(q).json()["state"], "cancelled")
        self.assertEqual(self.alice.get("/api/conversations/"+convo).json()["turns"], [])
        self.assertEqual(self.bob.get("/api/conversations/"+convo).status_code, 404)

    def test_late_answer_charged_but_hidden(self):
        path = self.ready()
        self.ask(path)
        def rollback(*args, **kwargs):
            self.mark(self.alice, path, 1, 0, 0)
            self.mark(self.alice, path, 2, 1, 4)
            return self.reply(*args, **kwargs)
        self.run_answer(rollback)
        self.assertTrue(Turn.objects.get().invalid)
        self.assertEqual(Usage.objects.get().debit, 50)
        self.assertIsNone(Turn.objects.get().result)
        self.assertIsNone(Usage.objects.get().checkpoint)

    def test_timeout_or_dead_worker_never_resends(self):
        path = self.ready()
        self.ask(path)
        self.run_answer(TimeoutError())
        self.assertEqual(Turn.objects.get().state, "uncertain")
        self.ask(path)
        task = claim(Turn.objects.all(), "retrieving")
        begin_call(task, 1, "test")
        Turn.objects.update(lease_until=timezone.now()-timedelta(seconds=1))
        self.assertTrue(recover())
        self.assertFalse(answer_once(self.runtime))
        self.assertEqual(Usage.objects.filter(state="uncertain").count(), 2)

    def test_no_evidence_releases_and_quota(self):
        path = self.upload(self.alice)
        index_once(self.runtime)
        self.ask(path, progress_revision=0)
        self.run_answer()
        self.assertTrue(Turn.objects.get().result["missing_evidence"])
        self.assertEqual(Usage.objects.get().debit, 0)
        Limits.objects.update(platform_tokens=0)
        self.assertEqual(self.ask(path, progress_revision=0).status_code, 429)

    def test_staged_response_recovery_avoids_second_call(self):
        path = self.ready()
        self.ask(path)
        with patch("backend.application.answering.publish", side_effect=RuntimeError("simulate write interruption")):
            self.run_answer()
        self.assertEqual(Turn.objects.get().state, "staged")
        self.assertIsNotNone(Turn.objects.get().result)
        Turn.objects.update(lease_until=timezone.now()-timedelta(seconds=1))
        self.run_answer()
        self.assertEqual(Turn.objects.get().state, "completed")
        self.assertEqual(Usage.objects.get().debit, 50)
        self.assertEqual(len(self.calls), 1)

    def test_rewind_before_send_skips_model_and_advancing_keeps_snapshot(self):
        path = self.ready()
        self.ask(path)
        original = self.runtime.embed
        def rewind(texts):
            self.mark(self.alice, path, 1, 0, 0)
            return original(texts)
        with patch.object(self.runtime, "embed", side_effect=rewind):
            self.run_answer()
        self.assertFalse(self.calls)
        self.assertEqual(Usage.objects.get().state, "released")
        self.mark(self.alice, path, 2, 1, 3)
        task = self.ask(path, progress_revision=3).json()
        self.mark(self.alice, path, 3, 2, 5)
        self.run_answer()
        value = self.alice.get("/api/questions/" + task["id"]).json()
        self.assertEqual(value["result"]["boundary"], dict(chapter=1, offset=3))
        self.assertEqual(value["book"]["progress_revision"], 4)

    def test_parallel_first_question_reserves_only_once(self):
        path = self.ready()
        request_id = str(uuid4())
        def ask(_):
            try:
                reader = Client()
                reader.force_login(self.a)
                return self.ask(path, reader, request_id=request_id).json()["id"]
            finally:
                connections.close_all()
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(ask, range(2))
        self.assertEqual(first, second)
        self.assertEqual(Usage.objects.count(), 1)
        self.assertEqual(Conversation.objects.count(), 1)

    def test_expired_retriever_cannot_release_a_reclaimed_reservation(self):
        from backend.application.execution import stage
        path = self.ready()
        self.ask(path)
        stale = claim(Turn.objects.all(), "retrieving")
        Turn.objects.update(lease_until=timezone.now()-timedelta(seconds=1))
        current = claim(Turn.objects.all(), "retrieving")
        with self.assertRaises(LostLease):
            stage(stale, {"answer": "过期结果"})
        self.assertEqual(Usage.objects.get().state, "reserved")
        self.assertEqual(current.generation, stale.generation + 1)

    def test_worker_skips_incompatible_version_including_recovery(self):
        path = self.ready()
        self.ask(path)
        with patch("backend.application.recovery.CURRENT_INDEX_VERSION", 999):
            self.assertFalse(answer_once(self.runtime))
        self.assertEqual(Turn.objects.get().state, "queued")
        with patch("backend.application.answering.publish", side_effect=RuntimeError):
            self.run_answer()
        Turn.objects.update(lease_until=timezone.now()-timedelta(seconds=1))
        with patch("backend.application.recovery.CURRENT_INDEX_VERSION", 999):
            self.assertFalse(answer_once(self.runtime))
        self.run_answer()
        self.assertEqual(Turn.objects.get().state, "completed")
        self.assertEqual(len(self.calls), 1)

    def test_empty_staged_result_recovery_after_deactivation(self):
        path = self.upload(self.alice)
        index_once(self.runtime)
        self.ask(path, progress_revision=0)
        with patch("backend.application.answering.publish", side_effect=RuntimeError):
            self.run_answer()
        Turn.objects.update(lease_until=timezone.now()-timedelta(seconds=1))
        User.objects.filter(pk=self.a.pk).update(is_active=False)
        self.run_answer()
        self.assertEqual(Turn.objects.get().state, "cancelled")
        self.assertEqual(Usage.objects.get().state, "released")
        self.assertFalse(self.calls)
