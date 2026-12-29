import uuid
from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.db import models as m
from django.utils import timezone


class Usage(m.Model):
    if TYPE_CHECKING:
        turn_id: uuid.UUID | None

    id = m.UUIDField(primary_key=True, default=uuid.uuid4)
    turn = m.ForeignKey("shuban.Turn", related_name="calls", null=True, on_delete=m.SET_NULL)
    sequence = m.PositiveIntegerField(default=1)
    request_hash = m.CharField(max_length=64, blank=True)
    input_tokens = m.PositiveBigIntegerField(null=True)
    output_tokens = m.PositiveBigIntegerField(null=True)
    purpose = m.CharField(max_length=16, default="answer")
    user = m.ForeignKey(User, on_delete=m.PROTECT)
    created = m.DateTimeField(default=timezone.now)
    provider = m.CharField(max_length=100)
    model = m.CharField(max_length=200)
    source = m.CharField(max_length=10)
    key_version = m.UUIDField()
    state = m.CharField(max_length=20, default="reserved")
    debit = m.PositiveBigIntegerField(default=0)
    tokens = m.PositiveBigIntegerField(null=True)
    sent = m.DateTimeField(null=True)
    # 只在策略尚未结束时保存已结算调用的重放数据，不作为会话展示。
    checkpoint = m.JSONField(null=True)

    class Meta:
        constraints = [m.UniqueConstraint(fields=["turn", "sequence"], name="one_call_per_step")]
        indexes = [m.Index(fields=["user", "created"], name="usage_user_time")]
