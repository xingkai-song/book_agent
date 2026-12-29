import uuid
from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.db import models as m
from django.utils import timezone

from backend.engine.domain import Position
from backend.library.models import Entry
from backend.infrastructure.queue.models import Leased
from backend.providers.models import Model


class Conversation(m.Model):
    if TYPE_CHECKING:
        entry_id: uuid.UUID

    id = m.UUIDField(primary_key=True, default=uuid.uuid4)
    entry = m.ForeignKey(Entry, on_delete=m.CASCADE)
    updated = m.DateTimeField(default=timezone.now)


PENDING = ("queued", "retrieving", "generating", "staged")


class Turn(Leased):
    id = m.UUIDField(primary_key=True, default=uuid.uuid4)
    user = m.ForeignKey(User, on_delete=m.CASCADE)
    conversation = m.ForeignKey(Conversation, on_delete=m.CASCADE)
    request_id = m.UUIDField()
    fingerprint = m.CharField(max_length=64)
    question = m.TextField()
    chapter = m.PositiveIntegerField()
    offset = m.PositiveIntegerField()
    revision = m.PositiveBigIntegerField()
    strategy = m.CharField(max_length=64, default="base")
    strategy_version = m.PositiveIntegerField(default=1)
    call_budget = m.PositiveSmallIntegerField(default=1)
    index_version = m.PositiveIntegerField()
    # 平台模式引用目录。BYOK 只通过 user 和 key_version 定位个人配置。
    model = m.ForeignKey(Model, null=True, on_delete=m.PROTECT)
    model_version = m.UUIDField(null=True)
    provider_version = m.UUIDField(null=True)
    key_version = m.UUIDField()
    source = m.CharField(max_length=10)
    result = m.JSONField(null=True)
    invalid = m.BooleanField(default=False)
    finished = m.DateTimeField(null=True)

    @property
    def position(self):
        return Position(self.chapter, self.offset)

    class Meta:
        indexes = [
            m.Index(fields=["index_version", "created"], condition=m.Q(state="queued"), name="turn_queue"),
            m.Index(fields=["index_version", "lease_until"], condition=m.Q(state__in=["retrieving", "generating", "staged"]), name="turn_expiry"),
            m.Index(fields=["conversation", "-created", "-id"], condition=m.Q(invalid=False), name="turn_history"),
            m.Index(fields=["user", "created"], name="turn_user_time"),
        ]
        unique_together = ("user", "request_id")
        constraints = [m.UniqueConstraint(fields=["conversation"], condition=m.Q(state__in=PENDING),
                                          name="one_pending_turn")]
