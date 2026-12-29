"""问答执行边界。按条目、轮次、调用记录的顺序加锁，网络调用不占事务。"""
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.utils import timezone

from backend.billing.models import Usage
from backend.billing.services import close_failed, finalize_calls
from backend.conversation.lifecycle import transition
from backend.conversation.models import Turn
from backend.errors import Problem
from backend.infrastructure.queue.leases import LostLease, locked
from backend.infrastructure.telemetry import event
from backend.library.selectors import owned


def current(task):
    entry = owned(task.user_id, task.conversation.entry_id, True)
    turn = locked(task)
    if turn.invalid or turn.position > entry.position or not turn.user.is_active:
        raise Problem("书籍、账号或进度已变化。")
    if turn.state != "staged" and turn.index_version != entry.book.active_version:
        raise Problem("索引已更新。")
    return entry, turn


@transaction.atomic
def stage(task, result):
    turn = locked(task)
    finalize_calls([turn.pk])
    transition(turn, "staged", result=result)
    task.state = "staged"


@transaction.atomic
def publish(task):
    try:
        _, turn = current(task)
    except (ObjectDoesNotExist, Problem):
        turn = locked(task)
        transition(turn, "cancelled", error="书籍或账号已变化。")
        return
    transition(turn, "completed", result=turn.result)
    event("answer_complete", task=task.pk, ms=round((turn.finished-turn.created).total_seconds()*1000))


def finish_uncertain(turn):
    if turn.state == "uncertain" and not Usage.objects.filter(turn=turn, state="uncertain").exists():
        transition(turn, "failed", error="已收到用量处理结果，本轮未取得可显示的回答。")


@transaction.atomic
def fail(task):
    turn = Turn.objects.select_for_update().get(pk=task.pk)
    if turn.generation != task.generation or turn.state not in ("retrieving", "generating"):
        return
    if turn.state == "retrieving" and turn.lease_until <= timezone.now():
        return
    uncertain = close_failed(turn)
    if uncertain:
        transition(turn, "uncertain", error="请求可能已计费，结果待核实。系统不会自动重发。")
    else:
        transition(turn, "failed", error="未能完成回答，请检查模型、密钥、余额或推理服务。")
    event("answer_failed", task=task.pk, state=turn.state)
