from contextlib import contextmanager
from datetime import timedelta
from threading import Event, Thread

from django.conf import settings
from django.db import connections, transaction
from django.db.models import Q
from django.utils import timezone

from backend.infrastructure.telemetry import event


class LostLease(Exception):
    pass


def deadline():
    return timezone.now() + timedelta(seconds=settings.LEASE_SECONDS)


@transaction.atomic
def claim(query, state):
    row = query.select_for_update(skip_locked=True, of=("self",)).filter(
        Q(state="queued") | Q(state=state, lease_until__lte=timezone.now())
    ).order_by("created").first()
    if row:
        event("claim", kind=type(row).__name__, task=row.pk, reclaimed=row.state != "queued",
              wait_ms=round((timezone.now()-row.created).total_seconds()*1000))
        row.state = state
        row.generation += 1
        row.lease_until = deadline()
        row.save(update_fields=["state", "generation", "lease_until"])
    return row


def active(task):
    return type(task).objects.filter(pk=task.pk, state=task.state, generation=task.generation,
                                     lease_until__gt=timezone.now())


def locked(task):
    row = active(task).select_for_update().first()
    if row is None or row.lease_until <= timezone.now():
        raise LostLease()
    return row


@contextmanager
def heartbeat(task):
    stop = Event()

    def renew():
        try:
            while not stop.wait(settings.LEASE_SECONDS / 3):
                active(task).update(lease_until=deadline())
        finally:
            connections.close_all()

    thread = Thread(target=renew, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
