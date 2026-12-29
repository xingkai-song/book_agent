"""一次伴读问答。调度和租约续期由 Worker 负责。"""
from django.db import transaction

from backend.application.execution import current, fail, publish, stage
from backend.application.model_calls import ModelCalls
from backend.conversation.history import safe_history
from backend.engine.strategies import STRATEGIES, Answerer
from backend.engine.validation import validate_payload
from backend.infrastructure.queue.leases import LostLease
from backend.infrastructure.telemetry import event
from backend.library.models import IndexJob
from backend.library.read_store import ReadStore


def execute_question(task, runtime):
    try:
        with transaction.atomic():
            entry, _ = current(task)
            job = IndexJob.objects.get(book_id=entry.book_id, version=task.index_version, state="ready")
            history = safe_history(task)
        store = ReadStore(job, task.position)
        spec = STRATEGIES[task.strategy, task.strategy_version]
        generate = ModelCalls(task)
        strategy: Answerer = spec.factory(store, runtime, generate=generate)
        result = strategy.ask(str(entry.book_id), task.question, history, boundary=task.position)
        validate_payload(store, str(entry.book_id), task.position, result)
        if result["retrieval"]["model_requests"] != generate.sequence:
            raise ValueError("模型调用次数与轨迹不符")
        stage(task, result)
        publish(task)
    except LostLease:
        return
    except Exception as exc:
        event("answer_error", task=task.pk, reason=type(exc).__name__)
        fail(task)
