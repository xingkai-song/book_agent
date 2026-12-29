from hashlib import sha256
from tempfile import TemporaryFile
from uuid import uuid4

from django.conf import settings
from django.core.files import File
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Min, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.utils import timezone

from reader.library import CURRENT_INDEX_VERSION as VERSION, Position
from .http import Problem, endpoint, integer, payload
from .models import Book, Chapter, Entry, IndexJob, Limits, Turn, Usage


def limits(user):
    return Limits.objects.select_for_update().get_or_create(user=user)[0]


def owned(user, pk, lock=False):
    entries = Entry.objects.select_related("book").defer("book__cover")
    if lock:
        entries = entries.select_for_update(of=("self",))
    return entries.get(pk=pk, user=user, removed=None)


def status(entry, job=None):
    book = entry.book
    job = job or IndexJob.objects.filter(book=book, version=VERSION).first()
    return dict(id=str(entry.pk), title=book.title, author=book.author,
                chapter_count=book.chapter_count, has_cover=int(bool(book.cover_type)),
                progress_chapter=entry.chapter, progress_offset=entry.offset,
                progress_revision=entry.revision, index_version=VERSION,
                total=job.total if job else 0, indexed=job.indexed if job else 0,
                index_state=job.state if job else "outdated", index_error=job.error or None if job else None)


def check_revision(entry, data):
    if integer(data, "progress_revision") != entry.revision:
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


def upload(request):
    if request.content_type != "application/epub+zip":
        raise Problem("请上传 EPUB 文件。", 415)
    digest = sha256()
    with TemporaryFile() as temp:
        while chunk := request.read(256 * 1024):
            if temp.tell() + len(chunk) > settings.MAX_UPLOAD:
                raise Problem("文件不能超过 64 MiB。", 413)
            digest.update(chunk)
            temp.write(chunk)
        size = temp.tell()
        temp.seek(0)
        if temp.read(4) != b"PK\x03\x04":
            raise Problem("文件并非有效的 EPUB 压缩包。")
        temp.seek(0)
        name = default_storage.save(f"epub/{uuid4().hex}.epub", File(temp))
    # 提交结果不明时保留对象给延迟清理，避免误删已经提交的原书。
    try:
        entry, created = register_upload(request.user, name, digest.hexdigest(), size)
    except Problem:
        default_storage.delete(name)
        raise
    if not created:
        default_storage.delete(name)
    return JsonResponse(status(entry), status=202)


@endpoint("GET", "POST")
def shelf(request):
    if request.method == "POST":
        return upload(request)
    entries = list(Entry.objects.filter(user=request.user, removed=None).order_by("-created")
                   .select_related("book").defer("book__cover"))
    jobs = {job.book_id: job for job in IndexJob.objects.filter(
        version=VERSION, book_id__in=[e.book_id for e in entries])}
    return [status(e, jobs.get(e.book_id)) for e in entries]


def invalidate(entry, boundary=None):
    turns = Turn.objects.filter(conversation__entry=entry, invalid=False)
    if boundary:
        first = turns.filter(Q(chapter__gt=boundary.chapter) |
                             Q(chapter=boundary.chapter, offset__gt=boundary.offset)
                             ).values("conversation_id").annotate(first=Min("created"))
        for row in list(first):
            cancel(turns.filter(conversation_id=row["conversation_id"], created__gte=row["first"]))
    else:
        cancel(turns)


def cancel(turns):
    ids = list(turns.select_for_update().values_list("pk", flat=True))
    turns.filter(pk__in=ids).update(invalid=True, state="cancelled", result=None,
                                   finished=timezone.now(), error="已回退进度或移除书籍。")
    Usage.objects.filter(turn_id__in=ids, state="reserved").update(state="released", debit=0)
    Usage.objects.filter(turn_id__in=ids).update(staged=None)


@endpoint("GET", "DELETE")
def detail(request, pk):
    if request.method == "DELETE":
        with transaction.atomic():
            limits(request.user)
            entry = owned(request.user, pk, True)
            book = Book.objects.select_for_update().defer("cover").get(pk=entry.book_id)
            invalidate(entry)
            entry.removed = timezone.now()
            entry.save(update_fields=["removed"])
            if not Entry.objects.filter(book=book, removed=None).exists():
                book.orphaned_at = entry.removed
                book.save(update_fields=["orphaned_at"])
        return {"ok": True}
    entry = owned(request.user, pk)
    chapters = Chapter.objects.filter(book=entry.book).order_by("number")
    return {**status(entry), "chapters": list(chapters.values("number", "title", "group_title", "length"))}


@endpoint("GET")
def summary(request, pk):
    return status(owned(request.user, pk))


@endpoint("GET")
def chapter(request, pk, number):
    entry = owned(request.user, pk)
    row = Chapter.objects.get(book=entry.book, number=number)
    return dict(number=number, title=row.title, group_title=row.group_title, length=row.length,
                paragraphs=[dict(start=a, end=b, text=row.text[a:b]) for a, b in row.ranges])


@endpoint("GET")
def cover(request, pk):
    book = owned(request.user, pk).book
    if book.cover_type not in {"image/png", "image/jpeg", "image/gif", "image/webp"}:
        raise Problem("无封面。", 404)
    return HttpResponse(bytes(book.cover), content_type=book.cover_type)


@endpoint("PUT")
@transaction.atomic
def progress(request, pk):
    data = payload(request, "chapter", "offset", "progress_revision")
    entry = owned(request.user, pk, True)
    check_revision(entry, data)
    pos = Position(integer(data, "chapter"), integer(data, "offset"))
    if not Chapter.objects.filter(book=entry.book, number=pos.chapter, length__gte=pos.offset).exists():
        raise Problem("已读位置超出正文。")
    if pos < entry.position:
        invalidate(entry, pos)
    entry.chapter, entry.offset = pos.chapter, pos.offset
    entry.revision += 1
    entry.save()
    return status(entry)


@endpoint("POST")
@transaction.atomic
def retry(request, pk):
    entry = owned(request.user, pk, True)
    job, _ = IndexJob.objects.select_for_update().get_or_create(book=entry.book, version=VERSION)
    if job.state == "failed":
        job.state, job.error = "queued", ""
        job.save()
    return status(entry, job)
