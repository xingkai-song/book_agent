"""按条目、轮次、调用记录的顺序加锁。外部推理和模型调用均在事务外。"""
from datetime import timedelta
from urllib.error import HTTPError

from django.core.exceptions import ObjectDoesNotExist
from django.db import connections, transaction
from django.utils import timezone

from reader.application import validate_payload
from reader.llm import request_model
from reader.strategies import BaseStrategy, filter_safe_history
from .http import Problem
from .leases import LostLease, claim, deadline, heartbeat, locked
from .models import IndexJob, Turn, Usage
from .providers import resolve
from .read_store import ReadStore
from .shelf import VERSION, owned
from .telemetry import event


def current(task):
    entry = owned(task.user_id, task.conversation.entry_id, True)
    turn = locked(task)
    if (turn.invalid or turn.position > entry.position or turn.index_version != VERSION
            or entry.book.active_version != VERSION or not turn.user.is_active):
        raise Problem("书籍、账号或进度已变化。")
    return entry, turn


@transaction.atomic
def begin_call(task):
    _, turn = current(task)
    target = resolve(turn.user_id, turn.source, model_id=turn.model_id, turn=turn,
                     profile_version=turn.key_version if turn.source == "personal" else None)
    config = target.credentials()
    call = Usage.objects.select_for_update().get(turn=turn, state="reserved")
    call.state, call.sent = "sending", timezone.now()
    call.save()
    turn.state = "generating"
    turn.save(update_fields=["state"])
    return config, call.pk


@transaction.atomic
def stage(task, result, usage):
    turn = Turn.objects.select_for_update().get(pk=task.pk)
    call = Usage.objects.select_for_update().get(turn=turn)
    # 取证进程在没有证据时也必须仍持有租约，否则会误释放接管者的预留。
    if call.state == "reserved":
        if (turn.generation != task.generation or turn.state != task.state
                or turn.lease_until <= timezone.now()):
            raise LostLease()
        call.state, call.debit = "released", 0
    elif call.state in ("sending", "uncertain"):
        tokens = usage.get("total_tokens")
        if type(tokens) is int and 0 <= tokens < 2**40:
            call.tokens = tokens
            call.debit = tokens if call.source == "platform" else 0
            call.state = "settled"
        else:
            call.state = "unreported"
    if not turn.invalid and turn.generation == task.generation and turn.state == task.state:
        call.staged = result
    call.save()


@transaction.atomic
def publish(task):
    _, turn = current(task)
    call = Usage.objects.select_for_update().get(turn=turn)
    if call.staged is None:
        raise LostLease()
    turn.result, turn.state, turn.finished = call.staged, "completed", timezone.now()
    turn.save()
    call.staged = None
    call.save(update_fields=["staged"])
    event("answer_complete", task=task.pk, call=call.pk,
          ms=round((turn.finished-turn.created).total_seconds()*1000))


@transaction.atomic
def fail(task, rejected=False, tokens=None):
    turn = Turn.objects.select_for_update().get(pk=task.pk)
    if (turn.generation != task.generation
            or (turn.state == "retrieving" and turn.lease_until <= timezone.now())):
        return
    call = Usage.objects.select_for_update().get(turn=turn)
    if call.staged is not None:
        return  # 写回失败，由恢复流程接手。
    if call.state == "reserved" or (call.state == "sending" and rejected):
        call.debit, call.state = 0, "released"
    elif call.state == "sending":
        if type(tokens) is int and 0 <= tokens < 2**40:
            call.state, call.tokens = "settled", tokens
            call.debit = tokens if call.source == "platform" else 0
        else:
            call.state = "uncertain"
    call.save()
    event("answer_failed", task=task.pk, call=call.pk, billing=call.state)
    if turn.invalid or turn.state not in ("retrieving", "generating"):
        return
    if call.state == "uncertain":
        turn.state, turn.error = "uncertain", "请求可能已计费，结果待核实。系统不会自动重发。"
    else:
        turn.state, turn.error = "failed", "未能完成回答，请检查模型、密钥、余额或推理服务。"
    turn.finished = timezone.now()
    turn.save()


def recover():
    # 已发送的调用不能按普通租约重新领取。只允许重放已持久化的结果。
    expired = Turn.objects.filter(state="generating", lease_until__lte=timezone.now()).first()
    if expired:
        with transaction.atomic():
            task = Turn.objects.select_for_update().filter(
                pk=expired.pk, state="generating", lease_until__lte=timezone.now()).first()
            if not task:
                return True
            if not Usage.objects.filter(turn=task, staged__isnull=False).exists():
                fail(task)
                return True
            task.generation += 1
            task.lease_until = deadline()
            task.save()
        try:
            publish(task)
        except (LostLease, ObjectDoesNotExist, Problem):
            with transaction.atomic():
                if Turn.objects.filter(pk=task.pk, generation=task.generation, state="generating").update(
                    state="cancelled", finished=timezone.now(), error="书籍或账号已变化。"
                ):
                    Usage.objects.filter(turn=task).update(staged=None)
        return True
    Usage.objects.filter(state="sending", purpose="test", sent__lt=timezone.now()-timedelta(minutes=5)).update(
        state="uncertain")
    Usage.objects.filter(state="sending", turn__invalid=True,
                         turn__lease_until__lte=timezone.now()).update(state="uncertain")
    return False


def answer_once(runtime):
    if recover():
        return True
    task = claim(Turn.objects.filter(invalid=False), "retrieving")
    if not task:
        return False
    usage = {}

    def generate(payload):
        config, call_id = begin_call(task)
        task.state = "generating"
        connections.close_all()
        event("model_send", task=task.pk, call=call_id, source=task.source)
        return request_model(config, {**payload, "max_tokens": 2048}, usage=usage)

    try:
        with heartbeat(task):
            with transaction.atomic():
                entry, _ = current(task)
                job = IndexJob.objects.get(book_id=entry.book_id, version=task.index_version, state="ready")
                prior = Turn.objects.filter(conversation=task.conversation, state="completed",
                                            invalid=False).order_by("-created")[:6]
                history = filter_safe_history([
                    {"question": t.question, "answer": t.result["answer"], "boundary": t.result["boundary"]}
                    for t in reversed(list(prior))], task.position)
            store = ReadStore(job, task.position)
            strategy = BaseStrategy(store, None, runtime, generate=generate)
            result = strategy.ask(str(entry.book_id), task.question, history, boundary=task.position)
            validate_payload(store, str(entry.book_id), task.position, result)
            stage(task, result, usage)
            publish(task)
    except LostLease:
        pass
    except Exception as exc:
        cause = exc
        while cause.__cause__:
            cause = cause.__cause__
        status = cause.code if isinstance(cause, HTTPError) else None
        event("answer_error", task=task.pk, reason=type(cause).__name__, upstream_status=status)
        fail(task, rejected=status in (400, 401, 403, 404, 429), tokens=usage.get("total_tokens"))
    return True
