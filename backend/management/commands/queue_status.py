import json
from statistics import quantiles, median

from django.core.management.base import BaseCommand
from django.db.models import Count, Min, Sum
from django.utils import timezone
from backend.billing.models import Usage
from backend.conversation.models import PENDING, Turn
from backend.application.recovery import compatible_turns
from backend.engine.domain import CURRENT_INDEX_VERSION
from backend.library.models import IndexJob


class Command(BaseCommand):
    help = "输出队列、租约、建库进度、问答延迟和待核实费用的脱敏统计"

    def handle(self, **options):
        now = timezone.now()
        result = {}
        for model in (IndexJob, Turn):
            rows = model.objects
            first = rows.filter(state="queued").aggregate(first=Min("created"))["first"]
            result[model.__name__] = {
                "states": {s: count for s, count in rows.values_list("state").annotate(Count("pk"))},
                "queued_seconds": int((now-first).total_seconds()) if first else 0,
                "expired": rows.filter(state__in=["building", "retrieving", "generating", "staged"], lease_until__lte=now).count(),
            }
        result["incompatible"] = {
            "index": IndexJob.objects.filter(state__in=["queued", "building"]).exclude(
                version=CURRENT_INDEX_VERSION).count(),
            "qa": Turn.objects.filter(invalid=False, state__in=PENDING).exclude(
                pk__in=compatible_turns().values("pk")).count(),
        }
        result["index"] = IndexJob.objects.aggregate(done=Sum("indexed"), total=Sum("total"))
        result["unsettled"] = Usage.objects.filter(state__in=["uncertain", "unreported"]).count()
        latencies = [(end-start).total_seconds() for start, end in Turn.objects.filter(
            state="completed").order_by("-finished").values_list("created", "finished")[:1000]]
        if len(latencies) > 1:
            result["qa_seconds"] = {"p50": median(latencies), "p95": quantiles(latencies, n=100, method="inclusive")[94]}
        self.stdout.write(json.dumps(result))
