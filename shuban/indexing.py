from contextlib import contextmanager
import signal
from time import monotonic
import numpy as np

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction

from reader.library import CURRENT_INDEX_VERSION as VERSION, BookFormatError, parse_epub, split_chapter
from .leases import LostLease, active, claim, heartbeat, locked
from .telemetry import event
from .models import Book, Chapter, Chunk, IndexJob


@contextmanager
def parse_timeout():
    def expired(*_):
        raise BookFormatError("解析超时。")
    old = signal.signal(signal.SIGALRM, expired)
    signal.alarm(60)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def chapters_for(book, parsed):
    for n, chapter in enumerate(parsed.chapters):
        text = "\n".join(chapter.paragraphs)
        start, ranges = 0, []
        for paragraph in chapter.paragraphs:
            end = start + len(paragraph)
            ranges.append([start, end])
            start = end + 1
        yield Chapter(book=book, number=n, title=chapter.title, group_title=chapter.group,
                      length=len(text), ranges=ranges, text=text, indexable=chapter.indexable)


def prepare(task):
    book = task.book
    if task.total:
        return
    if book.object_name:
        with default_storage.open(book.object_name, "rb") as stream:
            data = stream.read(settings.MAX_UPLOAD + 1)
        with parse_timeout():
            parsed = parse_epub(data)
            chapters = list(chapters_for(book, parsed))
        if book.chapter_count:
            old = Chapter.objects.filter(book=book).order_by("number").values_list("text", flat=True)
            if list(old) != [c.text for c in chapters]:
                raise BookFormatError("新版正文位置已改变，请管理员核对映射。")
    else:
        if IndexJob.objects.filter(book=book).exclude(version=task.version).exists():
            raise BookFormatError("缺少升级索引所需的原始 EPUB，请联系管理员核对。")
        chapters = list(Chapter.objects.filter(book=book).order_by("number"))
    selected = [c for c in chapters if c.indexable] or chapters
    chunks = []
    for c in selected:
        for a, b in split_chapter(c.text):
            chunks.append(Chunk(job=task, number=len(chunks), chapter=c.number, start=a, end=b, text=c.text[a:b]))
    if not chunks:
        raise BookFormatError("没有可用正文。")
    with transaction.atomic():
        job = locked(task)
        if not book.chapter_count:
            Chapter.objects.bulk_create(chapters, batch_size=100)
            Book.objects.filter(pk=book.pk).update(
                title=parsed.title, author=parsed.author, cover=parsed.cover, cover_type=parsed.cover_type or "",
                chapter_count=len(chapters))
        Chunk.objects.bulk_create(chunks, batch_size=500)
        job.total = task.total = len(chunks)
        job.save(update_fields=["total"])


@transaction.atomic
def commit_batch(task, rows, vectors):
    job = locked(task)
    if (not rows or any(r.job_id != job.pk for r in rows)
            or [r.number for r in rows] != list(range(job.indexed, job.indexed + len(rows)))
            or job.indexed + len(rows) > job.total):
        raise LostLease()
    if (vectors.ndim != 2 or len(vectors) != len(rows) or not vectors.shape[1]
            or job.dimension not in (0, vectors.shape[1]) or not np.isfinite(vectors).all()):
        raise ValueError("向量批次无效")
    job.dimension = vectors.shape[1]
    for row, vector in zip(rows, vectors, strict=True):
        row.vector = vector.astype("<f4", copy=False).tobytes()
    Chunk.objects.bulk_update(rows, ["vector"])
    job.indexed += len(rows)
    if job.indexed == job.total:
        if Chunk.objects.filter(job=job, vector__isnull=False).count() != job.total:
            raise ValueError("不完整索引")
        job.state = "ready"
        Book.objects.filter(pk=job.book_id, active_version__lte=job.version).update(active_version=job.version)
    job.save()
    task.indexed = job.indexed


def index_once(runtime, *, stopping=None):
    task = claim(IndexJob.objects.filter(version=VERSION, book__orphaned_at=None), "building")
    if task is None:
        return False
    try:
        with heartbeat(task):
            prepare(task)
            while task.indexed < task.total:
                if stopping is not None and stopping.is_set():
                    active(task).update(state="queued", lease_until=None)
                    break
                rows = list(Chunk.objects.filter(job=task, number__gte=task.indexed)
                            .order_by("number")[:settings.INDEX_BATCH])
                start = monotonic()
                commit_batch(task, rows, runtime.embed([r.text for r in rows]))
                event("index_batch", task=task.pk, count=len(rows), done=task.indexed,
                      ms=round((monotonic()-start)*1000))
    except LostLease:
        pass
    except Exception as exc:
        message = str(exc) if isinstance(exc, BookFormatError) else "建库失败，请检查文件与推理服务后重试。"
        active(task).update(state="failed", error=message)
        event("index_failed", task=task.pk, reason=type(exc).__name__)
    return True
