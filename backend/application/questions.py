"""提问入口统一身份、幂等、索引、费用与策略快照。"""
from dataclasses import dataclass
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from backend.accounts.quotas import limits
from backend.billing.services import reserve
from backend.conversation.models import Conversation, PENDING, Turn
from backend.engine.domain import CURRENT_INDEX_VERSION as VERSION
from backend.engine.strategies import STRATEGIES
from backend.errors import Problem
from backend.library.models import IndexJob
from backend.library.selectors import owned
from backend.library.services import check_revision
from backend.providers.services import resolve


@dataclass(frozen=True)
class Question:
    request_id: UUID
    fingerprint: str
    text: str
    revision: int
    source: str
    conversation_id: UUID | None
    model_id: int | None
    profile_version: UUID | None


@transaction.atomic
def submit_question(user, entry_id, cmd: Question):
    quota = limits(user)
    entry = owned(user, entry_id, True)
    turns = Turn.objects.filter(user=user)
    prior = turns.filter(request_id=cmd.request_id).first()
    if prior:
        if prior.fingerprint != cmd.fingerprint or prior.conversation.entry_id != entry.pk:
            raise Problem("此请求编号已用于其他问题。", 409, "request_conflict")
        return prior, entry
    check_revision(entry, cmd.revision)
    if entry.book.active_version != VERSION or not IndexJob.objects.filter(
        book_id=entry.book_id, version=VERSION, state="ready"
    ).exists():
        raise Problem("请等待索引完成。", 409, "index_pending")
    target = resolve(user, cmd.source, model_id=cmd.model_id, profile_version=cmd.profile_version)
    if (turns.filter(created__date=timezone.localdate()).count() >= quota.questions_per_day or
            turns.filter(state__in=PENDING).count() >= quota.concurrent):
        raise Problem("已达到今日问答次数或同时提问上限。", 429)
    strategy = STRATEGIES.get(settings.READING_STRATEGY)
    if not strategy or not strategy.purposes:
        raise Problem("伴读策略不可用。", 503)
    if cmd.conversation_id is None:
        conversation = Conversation.objects.create(entry=entry)
    else:
        conversation = Conversation.objects.get(pk=cmd.conversation_id, entry=entry)
        if turns.filter(conversation=conversation, state__in=PENDING).exists():
            raise Problem("本对话还有问题正在处理。", 409, "busy")
        conversation.updated = timezone.now()
        conversation.save(update_fields=["updated"])
    name, version = settings.READING_STRATEGY
    turn = Turn.objects.create(
        user=user, conversation=conversation, request_id=cmd.request_id, fingerprint=cmd.fingerprint,
        question=cmd.text, chapter=entry.chapter, offset=entry.offset, revision=entry.revision,
        strategy=name, strategy_version=version, call_budget=len(strategy.purposes),
        index_version=VERSION, model=target.platform_model,
        model_version=target.platform_model.revision if target.platform_model else None,
        provider_version=target.provider.revision if target.provider else None,
        key_version=target.version, source=cmd.source)
    reserve(turn, quota, target, strategy.purposes)
    return turn, entry
