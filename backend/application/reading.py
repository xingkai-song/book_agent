"""进度、历史和预留费用在同一条目锁下变更。"""
from django.db import transaction

from backend.accounts.quotas import limits
from backend.billing.services import finalize_calls
from backend.conversation.lifecycle import invalidate
from backend.library.models import Book
from backend.library.selectors import owned
from backend.library.services import check_revision, mark_removed, validate_position


@transaction.atomic
def change_progress(user, pk, revision, position):
    entry = owned(user, pk, True)
    check_revision(entry, revision)
    validate_position(entry, position)
    if position < entry.position:
        finalize_calls(invalidate(entry, position))
    entry.chapter, entry.offset = position.chapter, position.offset
    entry.revision += 1
    entry.save(update_fields=["chapter", "offset", "revision"])
    return entry


@transaction.atomic
def remove_book(user, pk):
    limits(user)
    entry = owned(user, pk, True)
    book = Book.objects.select_for_update().defer("cover").get(pk=entry.book_id)
    finalize_calls(invalidate(entry))
    mark_removed(entry, book)
