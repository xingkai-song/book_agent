"""历史游标只在当前账号、书架条目和可见会话内解析。"""
from django.db import transaction
from django.db.models import F, Func, JSONField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Substr

from backend.conversation.models import Conversation, Turn
from backend.engine.strategies import MAX_HISTORY_TURNS, filter_safe_history
from backend.library.selectors import owned, status

PAGE_SIZE = 20


def safe_history(task):
    prior = Turn.objects.filter(conversation_id=task.conversation_id, state="completed", invalid=False).order_by(
        "-created", "-id").values("question", "result__answer", "result__boundary")[:MAX_HISTORY_TURNS]
    return filter_safe_history([
        {"question": t["question"], "answer": t["result__answer"], "boundary": t["result__boundary"]}
        for t in reversed(list(prior))], task.position)


def serialize(turn, entry, *, compact=False):
    data = dict(id=turn.id, conversation_id=turn.conversation_id, state=turn.state,
                progress_revision=entry.revision)
    if turn.invalid or turn.position > entry.position:
        return {**data, "state": "cancelled", "error": "已读位置已回退。"}
    result = None
    if turn.state == "completed":
        result = turn.summary if compact else turn.result
    return {**data, "question": turn.question, "error": turn.error,
            "boundary": {"chapter": turn.chapter, "offset": turn.offset}, "result": result}


def projection(rows, compact):
    if not compact:
        return rows
    # PostgreSQL 在数据库内裁去候选轨迹，避免传输到 Web 进程。
    return rows.defer("result").annotate(summary=Func(
        F("result"), Value("retrieval"), function="", template="(%(expressions)s)",
        arg_joiner=" - ", output_field=JSONField()))


@transaction.atomic
def question(user, pk, *, compact=False):
    rows = Turn.objects.filter(pk=pk, user=user)
    entry_id = rows.values_list("conversation__entry_id", flat=True).get()
    entry = owned(user, entry_id, True)
    turn = projection(rows, compact).get()
    return {**serialize(turn, entry, compact=compact), "book": status(entry)}


@transaction.atomic
def conversations(user, pk):
    entry = owned(user, pk, True)
    first = Turn.objects.filter(
        conversation_id=OuterRef("pk"), invalid=False
    ).filter(Q(chapter__lt=entry.chapter) | Q(chapter=entry.chapter, offset__lte=entry.offset)
             ).order_by("created", "id").values("question")[:1]
    items = Conversation.objects.filter(entry=entry).annotate(
        title=Substr(Subquery(first), 1, 40)).filter(title__isnull=False).order_by("-updated")
    return {"items": list(items.values("id", "title")), "book": status(entry)}


@transaction.atomic
def history(user, pk, *, before=None, compact=False):
    convo = Conversation.objects.get(pk=pk, entry__user=user, entry__removed=None)
    entry = owned(user, convo.entry_id, True)
    rows = Turn.objects.filter(conversation=convo, invalid=False)
    if before:
        pivot = rows.only("created").get(pk=before)
        rows = rows.filter(Q(created__lt=pivot.created) | Q(created=pivot.created, id__lt=pivot.pk))
    page = list(projection(rows, compact).order_by("-created", "-id")[:PAGE_SIZE+1])
    more = page[PAGE_SIZE-1].id if len(page) > PAGE_SIZE else None
    return {"turns": [serialize(t, entry, compact=compact) for t in reversed(page[:PAGE_SIZE])],
            "before": more, "book": status(entry)}
