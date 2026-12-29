"""按调用序号预留和结算。调用方先锁用户配额或所属问答，最后锁调用记录。"""
from django.db.models import Sum
from django.utils import timezone

from backend.billing.models import Usage
from backend.errors import Problem

RESERVE = 32000


def begin_test(user, receipt):
    if Usage.objects.filter(user=user, purpose="test", created__date=timezone.localdate()).count() >= 20:
        raise Problem("今日个人配置测试次数已达上限。", 429)
    return Usage.objects.create(user=user, purpose="test", source="personal", sent=timezone.now(),
                                **receipt, state="sending")


def reserve(turn, quota, target, purposes):
    debit = RESERVE if turn.source == "platform" else 0
    if debit:
        used = Usage.objects.filter(user=turn.user, created__date=timezone.localdate()).aggregate(
            total=Sum("debit"))["total"] or 0
        if used + debit * len(purposes) > quota.platform_tokens:
            raise Problem(f"今日平台剩余 {max(0, quota.platform_tokens-used)} Token，无法预留本轮额度。", 429)
    Usage.objects.bulk_create([
        Usage(user=turn.user, turn=turn, sequence=i, source=turn.source, debit=debit,
              purpose=purpose, **target.receipt())
        for i, purpose in enumerate(purposes, 1)
    ])


def finalize_calls(ids):
    """释放剩余预留并清除重放数据，保留已发送步骤的账单。"""
    if ids:
        calls = Usage.objects.filter(turn_id__in=ids)
        calls.filter(state="reserved").update(state="released", debit=0)
        calls.filter(checkpoint__isnull=False).update(checkpoint=None)


def token_count(value):
    return value if type(value) is int and 0 <= value < 2**40 else None


def settle(call, usage, *, failed=False, rejected=False):
    if call.state not in ("sending", "uncertain"):
        return
    call.input_tokens = token_count(usage.get("prompt_tokens"))
    call.output_tokens = token_count(usage.get("completion_tokens"))
    call.tokens = token_count(usage.get("total_tokens"))
    if call.tokens is not None:
        call.state = "settled"
        call.debit = call.tokens if call.source == "platform" else 0
    elif rejected:
        call.state, call.debit = "released", 0
    else:
        call.state = "uncertain" if failed else "unreported"
    call.save()


def close_failed(turn):
    for call in Usage.objects.select_for_update().filter(turn=turn, state="sending"):
        settle(call, {}, failed=True)
    finalize_calls([turn.pk])
    return Usage.objects.filter(turn=turn, state="uncertain").exists()
