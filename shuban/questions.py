from hashlib import sha256
import json

from django.db import transaction
from django.db.models import OuterRef, Q, Subquery, Sum
from django.db.models.functions import Substr
from django.http import JsonResponse
from django.utils import timezone

from .http import Problem, endpoint, identifier, integer, payload, string
from .models import Conversation, IndexJob, PENDING, Turn, Usage
from .providers import resolve
from .shelf import VERSION, check_revision, limits, owned, status

RESERVE = 32000


def serialize(turn, entry):
    data = dict(id=turn.id, conversation_id=turn.conversation_id, state=turn.state,
                progress_revision=entry.revision)
    if turn.invalid or turn.position > entry.position:
        return {**data, "state": "cancelled", "error": "已读位置已回退。"}
    return {**data, "question": turn.question, "error": turn.error,
            "boundary": {"chapter": turn.chapter, "offset": turn.offset},
            "result": turn.result if turn.state == "completed" else None}


@endpoint("POST")
@transaction.atomic
def submit(request, pk):
    data = payload(request, "question", "request_id", "conversation_id", "progress_revision",
                   "model_id", "profile_version", "source")
    user = request.user
    quota = limits(user)
    entry = owned(user, pk, True)
    request_id = identifier(data, "request_id")
    fingerprint = sha256(json.dumps([str(pk), data], sort_keys=True).encode()).hexdigest()
    prior = Turn.objects.filter(user=user, request_id=request_id).first()
    if prior:
        if prior.fingerprint != fingerprint:
            raise Problem("此请求编号已用于其他问题。", 409, "request_conflict")
        return JsonResponse(serialize(prior, entry), status=202)
    check_revision(entry, data)
    if entry.book.active_version != VERSION or not IndexJob.objects.filter(
        book_id=entry.book_id, version=VERSION, state="ready"
    ).exists():
        raise Problem("请等待索引完成。", 409, "index_pending")
    question = string(data, "question", 2000)
    source = string(data, "source")
    target = resolve(user, source,
                     model_id=integer(data, "model_id") if "model_id" in data else None,
                     profile_version=identifier(data, "profile_version") if "profile_version" in data else None)
    turns = Turn.objects.filter(user=user)
    today = timezone.localdate()
    if (turns.filter(created__date=today).count() >= quota.questions_per_day or
            turns.filter(state__in=PENDING).count() >= quota.concurrent):
        raise Problem("已达到今日问答次数或同时提问上限。", 429)
    reserve = RESERVE if source == "platform" else 0
    if reserve:
        used = Usage.objects.filter(user=user, created__date=today).aggregate(total=Sum("debit"))["total"] or 0
        if used + reserve > quota.platform_tokens:
            raise Problem(f"今日平台剩余 {max(0, quota.platform_tokens-used)} Token，无法预留本轮额度。", 429)
    if data.get("conversation_id") is None:
        conversation = Conversation.objects.create(entry=entry)
    else:
        conversation = Conversation.objects.get(pk=identifier(data, "conversation_id"), entry=entry)
        if turns.filter(conversation=conversation, state__in=PENDING).exists():
            raise Problem("本对话还有问题正在处理。", 409, "busy")
        conversation.updated = timezone.now()
        conversation.save()
    turn = Turn.objects.create(
        user=user, conversation=conversation, request_id=request_id, fingerprint=fingerprint,
        question=question, chapter=entry.chapter, offset=entry.offset, revision=entry.revision,
        index_version=VERSION, model=target.platform_model,
        model_version=target.platform_model.revision if target.platform_model else None,
        provider_version=target.provider.revision if target.provider else None,
        key_version=target.version, source=source)
    Usage.objects.create(user=user, turn=turn, source=source, debit=reserve, **target.receipt())
    return JsonResponse(serialize(turn, entry), status=202)


@endpoint("GET")
@transaction.atomic
def question(request, pk):
    entry_id = Turn.objects.values_list("conversation__entry_id", flat=True).get(pk=pk, user=request.user)
    entry = owned(request.user, entry_id, True)
    turn = Turn.objects.get(user=request.user, pk=pk)
    return {**serialize(turn, entry), "book": status(entry)}


@endpoint("GET")
@transaction.atomic
def conversations(request, pk):
    entry = owned(request.user, pk, True)
    first = Turn.objects.filter(
        conversation_id=OuterRef("pk"), invalid=False
    ).filter(Q(chapter__lt=entry.chapter) | Q(chapter=entry.chapter, offset__lte=entry.offset)
             ).order_by("created").values("question")[:1]
    items = Conversation.objects.filter(entry=entry).annotate(
        title=Substr(Subquery(first), 1, 40)).filter(title__isnull=False).order_by("-updated")
    return {"items": list(items.values("id", "title")), "book": status(entry)}


@endpoint("GET")
@transaction.atomic
def history(request, pk):
    convo = Conversation.objects.get(pk=pk, entry__user=request.user, entry__removed=None)
    entry = owned(request.user, convo.entry_id, True)
    turns = Turn.objects.filter(conversation=convo, invalid=False).order_by("created")
    return {"turns": [serialize(t, entry) for t in turns], "book": status(entry)}
