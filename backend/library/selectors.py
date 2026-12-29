from backend.engine.domain import CURRENT_INDEX_VERSION as VERSION
from backend.library.models import Chapter, Entry, IndexJob


def owned(user, pk, lock=False):
    entries = Entry.objects.select_related("book").defer("book__cover")
    if lock:
        entries = entries.select_for_update(of=("self",))
    return entries.get(pk=pk, user=user, removed=None)


def status(entry, job=None, *, fetched=False):
    book = entry.book
    if not fetched:
        job = IndexJob.objects.filter(book=book, version=VERSION).first()
    return dict(id=str(entry.pk), title=book.title, author=book.author,
                chapter_count=book.chapter_count, has_cover=int(bool(book.cover_type)),
                progress_chapter=entry.chapter, progress_offset=entry.offset,
                progress_revision=entry.revision, index_version=VERSION,
                total=job.total if job else 0, indexed=job.indexed if job else 0,
                index_state=job.state if job else "outdated", index_error=job.error or None if job else None)


def list_shelf(user):
    entries = list(Entry.objects.filter(user=user, removed=None).order_by("-created")
                   .select_related("book").defer("book__cover"))
    jobs = {job.book_id: job for job in IndexJob.objects.filter(
        version=VERSION, book_id__in=[e.book_id for e in entries])}
    return [status(e, jobs.get(e.book_id), fetched=True) for e in entries]


def contents(user, pk):
    entry = owned(user, pk)
    chapters = Chapter.objects.filter(book=entry.book).order_by("number")
    return {**status(entry), "chapters": list(chapters.values("number", "title", "group_title", "length"))}


def chapter_body(user, pk, number):
    entry = owned(user, pk)
    row = Chapter.objects.get(book=entry.book, number=number)
    return dict(number=number, title=row.title, group_title=row.group_title, length=row.length,
                paragraphs=[dict(start=a, end=b, text=row.text[a:b]) for a, b in row.ranges])
