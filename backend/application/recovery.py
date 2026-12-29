"""重放已暂存的最终回答。发送状态不明的模型调用只能人工核实。"""
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from backend.application.execution import fail, publish
from backend.billing.models import Usage
from backend.conversation.models import Turn
from backend.engine.domain import CURRENT_INDEX_VERSION
from backend.engine.strategies import STRATEGIES
from backend.infrastructure.queue.leases import LostLease, deadline


def compatible_turns():
    supported = Q(pk__in=[])
    for name, version in STRATEGIES:
        supported |= Q(strategy=name, strategy_version=version)
    return Turn.objects.filter(supported, invalid=False, index_version=CURRENT_INDEX_VERSION)


def recover():
    now = timezone.now()
    with transaction.atomic():
        task = compatible_turns().select_for_update(skip_locked=True).filter(
            state__in=["generating", "staged"], lease_until__lte=now).order_by("lease_until").first()
        if task:
            if task.state == "generating":
                fail(task)
                return True
            task.generation += 1
            task.lease_until = deadline()
            task.save(update_fields=["generation", "lease_until"])
    if task:
        try:
            publish(task)
        except LostLease:
            pass
        return True
    Usage.objects.filter(state="sending", purpose="test", sent__lt=now-timedelta(minutes=5)).update(
        state="uncertain")
    Usage.objects.filter(state="sending", turn__invalid=True, turn__lease_until__lte=now).update(
        state="uncertain")
    return False
