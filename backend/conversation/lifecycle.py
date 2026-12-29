from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from backend.conversation.models import Turn


def invalidate(entry, boundary=None):
    turns = Turn.objects.filter(conversation__entry=entry, invalid=False)
    if boundary:
        # 按历史接口的 (created, id) 顺序，一次锁定每个会话首个越界轮及其后续所有轮次。
        unsafe = Turn.objects.filter(conversation_id=OuterRef("conversation_id"), invalid=False).filter(
            Q(chapter__gt=boundary.chapter) | Q(chapter=boundary.chapter, offset__gt=boundary.offset)
        ).filter(Q(created__lt=OuterRef("created")) |
                 Q(created=OuterRef("created"), id__lte=OuterRef("id")))
        turns = turns.filter(Exists(unsafe))
    ids = list(turns.select_for_update(of=("self",)).values_list("pk", flat=True))
    Turn.objects.filter(pk__in=ids).update(invalid=True, state="cancelled", result=None,
                                           finished=timezone.now(), error="已回退进度或移除书籍。")
    return ids


def transition(turn, state, *, result=None, error=""):
    """调用方已锁定轮次。只有 completed 的结果能经接口返回。"""
    allowed = {
        "retrieving": {"generating", "staged", "failed", "cancelled"},
        "generating": {"retrieving", "failed", "uncertain"},
        "staged": {"completed", "cancelled"},
        "uncertain": {"failed"},
    }
    if state not in allowed.get(turn.state, set()):
        raise ValueError(f"无效问答状态转换 {turn.state} -> {state}")
    if state in ("staged", "completed") and result is None:
        raise ValueError("缺少已校验回答")
    turn.state, turn.result, turn.error = state, result, error
    if state in ("completed", "failed", "cancelled", "uncertain"):
        turn.finished = timezone.now()
    turn.save(update_fields=["state", "result", "error", "finished"])
