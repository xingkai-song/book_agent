"""每一步先登记，再发送。只重放同一任务、序号和请求内容对应的已保存响应。"""
from hashlib import sha256
import json
from urllib.error import HTTPError

from django.db import connections, transaction
from django.utils import timezone

from backend.application.execution import current, fail, finish_uncertain
from backend.billing.models import Usage
from backend.billing.services import settle
from backend.conversation.lifecycle import transition
from backend.conversation.models import Turn
from backend.engine.ports import ModelRequestError
from backend.infrastructure.llm import request_model
from backend.infrastructure.queue.leases import LostLease
from backend.infrastructure.telemetry import event
from backend.providers.services import resolve


@transaction.atomic
def begin_call(task, sequence, digest):
    _, turn = current(task)
    if not 1 <= sequence <= turn.call_budget:
        raise ModelRequestError("已达到本轮模型调用上限。")
    call = Usage.objects.select_for_update().get(turn=turn, sequence=sequence)
    if call.state != "reserved":
        if call.checkpoint is not None and call.request_hash == digest:
            return call, None
        raise ModelRequestError("调用记录与当前执行不符，禁止重发。")
    target = resolve(turn.user_id, turn.source, model_id=turn.model_id, turn=turn,
                     profile_version=turn.key_version if turn.source == "personal" else None)
    config = target.credentials()
    call.request_hash, call.state, call.sent = digest, "sending", timezone.now()
    call.save(update_fields=["request_hash", "state", "sent"])
    transition(turn, "generating")
    return call, config


@transaction.atomic
def record_reply(task, call_id, reply, usage):
    turn = Turn.objects.select_for_update().get(pk=task.pk)
    call = Usage.objects.select_for_update().get(pk=call_id, turn=turn)
    # 回退或租约丢失后仍核算真实消耗，不再保存可重放内容。
    settle(call, usage)
    if turn.invalid or turn.generation != task.generation or turn.state != "generating":
        finish_uncertain(turn)
        return False
    call.checkpoint = reply
    call.save(update_fields=["checkpoint"])
    transition(turn, "retrieving")
    return True


@transaction.atomic
def record_error(task, call_id, usage, *, rejected):
    # 先按调用编号记账，避免回退或超时恢复与供应商的拒绝响应交错时遗留预留。
    turn = Turn.objects.select_for_update().get(pk=task.pk)
    call = Usage.objects.select_for_update().get(pk=call_id, turn=turn)
    settle(call, usage, failed=True, rejected=rejected)
    if turn.state == "generating":
        fail(task)
    else:
        finish_uncertain(turn)


class ModelCalls:
    def __init__(self, task):
        self.task = task
        self.sequence = 0

    def __call__(self, payload):
        self.sequence += 1
        body = {**payload, "max_tokens": 2048}
        digest = sha256(json.dumps(body, sort_keys=True, allow_nan=False).encode()).hexdigest()
        call, config = begin_call(self.task, self.sequence, digest)
        if config is None:
            return call.checkpoint
        self.task.state = "generating"
        connections.close_all()
        event("model_send", task=self.task.pk, call=call.pk, sequence=self.sequence, source=self.task.source)
        usage = {}
        try:
            reply = request_model(config, body, usage=usage)
        except Exception as exc:
            cause = exc
            while cause.__cause__:
                cause = cause.__cause__
            status = cause.code if isinstance(cause, HTTPError) else None
            record_error(self.task, call.pk, usage, rejected=status in (400, 401, 403, 404, 429))
            raise
        if not record_reply(self.task, call.pk, reply, usage):
            raise LostLease()
        self.task.state = "retrieving"
        return reply
