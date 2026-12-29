from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from backend.accounts.quotas import limits
from backend.engine.domain import CURRENT_INDEX_VERSION as VERSION
from backend.errors import Problem
from backend.library.models import Book, Chapter, Entry, IndexJob
from backend.library.selectors import owned, status


def check_revision(entry, revision):
    if revision != entry.revision:
        raise Problem("另一台设备更新了进度，请确认后重试。", 409, "progress_changed", book=status(entry))


def check_storage(user, size):
    quota = limits(user)
    entries = Entry.objects.filter(user=user)
    if entries.filter(created__date=timezone.localdate()).count() >= quota.uploads_per_day:
        raise Problem("今日上传次数已用完。", 429)
    used = entries.filter(removed=None).aggregate(size=Sum("book__size"))["size"] or 0
    if used + size > quota.storage_mb * 1024**2:
        raise Problem("个人书架空间不足。", 429)


@transaction.atomic
def register_upload(user, name, digest, size):
    limits(user)
    book, created = Book.objects.select_for_update().get_or_create(
        digest=digest, defaults={"object_name": name, "size": size})
    entry = Entry.objects.filter(book=book, user=user, removed=None).first()
    if not entry:
        check_storage(user, size)
        entry = Entry.objects.create(user=user, book=book)
        if book.orphaned_at:
            book.orphaned_at = None
            book.save(update_fields=["orphaned_at"])
    IndexJob.objects.get_or_create(book=book, version=VERSION)
    return entry, created


def validate_position(entry, pos):
    if not Chapter.objects.filter(book=entry.book, number=pos.chapter, length__gte=pos.offset).exists():
        raise Problem("已读位置超出正文。")


def mark_removed(entry, book):
    entry.removed = timezone.now()
    entry.save(update_fields=["removed"])
    if not Entry.objects.filter(book=book, removed=None).exists():
        book.orphaned_at = entry.removed
        book.save(update_fields=["orphaned_at"])


@transaction.atomic
def retry(user, pk):
    entry = owned(user, pk, True)
    job, _ = IndexJob.objects.select_for_update().get_or_create(book=entry.book, version=VERSION)
    if job.state == "failed":
        job.state, job.error = "queued", ""
        job.save()
    return status(entry, job)
