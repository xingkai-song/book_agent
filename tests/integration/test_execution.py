"""跨事务、重启和多连接的问答执行保证。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

from django.db import connection, connections, transaction
from django.test import override_settings
from django.utils import timezone

from backend.application.model_calls import record_reply
from backend.billing.models import Usage
from backend.conversation.models import Turn
from backend.engine.strategies import STRATEGIES, BaseStrategy, Strategy
from backend.providers.services import resolve
from backend.workers.qa import answer_once
from tests.support import ReaderTestCase


class TwoSteps(BaseStrategy):
    def ask(self, book_id, question, history=(), *, boundary):
        self.generate({"messages": [{"role": "user", "content": question}]})
        answer = super().ask(book_id, question, history, boundary=boundary)
        answer["retrieval"]["model_requests"] += 1
        return answer


@override_settings(READING_STRATEGY=("test", 1))
class ExecutionTests(ReaderTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(STRATEGIES, {("test", 1): Strategy(TwoSteps, ("plan", "answer"))}))
        self.path = self.ready()

    def interrupt(self):
        def crash(*args):
            record_reply(*args)
            raise SystemExit

        self.ask(self.path)
        with patch("backend.application.model_calls.record_reply", side_effect=crash), self.assertRaises(SystemExit):
            self.run_answer()
        Turn.objects.update(lease_until=timezone.now()-timedelta(seconds=1))

    def test_restart_replays_only_the_settled_step(self):
        self.interrupt()
        self.assertEqual(Turn.objects.get().state, "retrieving")
        self.assertEqual(list(Usage.objects.order_by("sequence").values_list("state", "debit")),
                         [("settled", 50), ("reserved", 32000)])
        with patch.dict(STRATEGIES, {}, clear=True):
            self.assertFalse(answer_once(self.runtime))
        self.run_answer()
        self.assertEqual(Turn.objects.get().state, "completed")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(list(Usage.objects.order_by("sequence").values_list("purpose", "debit", "checkpoint")),
                         [("plan", 50, None), ("answer", 50, None)])

    def test_replay_rejects_changed_body(self):
        self.interrupt()
        Usage.objects.filter(sequence=1).update(request_hash="changed")
        self.run_answer()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(Turn.objects.get().state, "failed")
        self.assertEqual(Usage.objects.get(sequence=2).debit, 0)
        self.assertFalse(Usage.objects.exclude(checkpoint=None).exists())

    def test_rewind_clears_checkpoint_without_reversing_spend(self):
        self.interrupt()
        self.mark(self.alice, self.path, 1, 0, 0)
        self.assertFalse(answer_once(self.runtime))
        self.assertEqual(list(Usage.objects.order_by("sequence").values_list("debit", "checkpoint")),
                         [(50, None), (0, None)])

    def test_call_budget_is_enforced_before_network(self):
        with patch.dict(STRATEGIES, {("test", 1): Strategy(TwoSteps, ("plan",))}):
            self.ask(self.path)
            self.run_answer()
        self.assertEqual(Turn.objects.get().state, "failed")
        self.assertEqual(Usage.objects.get().debit, 50)
        self.assertEqual(len(self.calls), 1)

    def test_platform_reads_share_locks_across_connections(self):
        self.ask(self.path)
        turn = Turn.objects.get()

        def parallel_read():
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '750ms'")
                    return resolve(self.b, "platform", model_id=self.model.pk, turn=turn).version
            finally:
                connections.close_all()

        with ThreadPoolExecutor(1) as pool, transaction.atomic():
            first = resolve(self.a, "platform", model_id=self.model.pk, turn=turn)
            self.assertEqual(first.version, pool.submit(parallel_read).result(timeout=4))

    def test_compact_page_and_private_detail(self):
        with patch("backend.conversation.history.PAGE_SIZE", 1):
            first = self.ask(self.path).json()
            self.run_answer()
            second = self.ask(self.path, conversation_id=first["conversation_id"]).json()
            self.run_answer()
            url = "/api/conversations/" + first["conversation_id"] + "?compact=1"
            page = self.alice.get(url).json()
            self.assertEqual(page["before"], second["id"])
            self.assertNotIn("retrieval", page["turns"][0]["result"])
            older = self.alice.get(url + "&before=" + page["before"]).json()
            self.assertEqual(older["turns"][0]["id"], first["id"])
            self.assertIsNone(older["before"])
            detail = "/api/questions/" + first["id"]
            self.assertIn("retrieval", self.alice.get(detail).json()["result"])
            self.assertNotIn("retrieval", self.alice.get(detail + "?compact=1").json()["result"])
            self.assertEqual(self.bob.get(detail).status_code, 404)
            self.mark(self.alice, self.path, 1, 0, 0)
            self.assertNotIn("result", self.alice.get(detail).json())
            self.assertEqual(self.alice.get(url + "&before=" + page["before"]).status_code, 404)

    def test_late_receipt_after_timeout_settles_without_publishing(self):
        from backend.application.model_calls import begin_call
        from backend.application.recovery import recover
        from backend.infrastructure.queue.leases import claim
        self.ask(self.path)
        task = claim(Turn.objects.all(), "retrieving")
        call, _ = begin_call(task, 1, "digest")
        Turn.objects.update(lease_until=timezone.now()-timedelta(seconds=1))
        self.assertTrue(recover())
        self.assertEqual(Turn.objects.get().state, "uncertain")
        self.assertFalse(record_reply(task, call.id, {"content": "迟到"}, {"total_tokens": 42}))
        self.assertEqual(Turn.objects.get().state, "failed")
        self.assertEqual(Usage.objects.get(sequence=1).debit, 42)
        self.assertFalse(Usage.objects.exclude(checkpoint=None).exists())
        self.assertFalse(answer_once(self.runtime))

    def test_reconciling_unreported_first_step_keeps_uncertain_second(self):
        from io import StringIO
        from django.core.management import call_command

        def incomplete(config, body, *, usage):
            if self.calls:
                raise TimeoutError
            response = self.reply(config, body, usage=usage)
            usage.clear()
            return response

        self.ask(self.path)
        self.run_answer(incomplete)
        for step, state in [(1, "uncertain"), (2, "failed")]:
            call_command("reconcile", str(Usage.objects.get(sequence=step).pk), tokens=45, stdout=StringIO())
            self.assertEqual(Turn.objects.get().state, state)
