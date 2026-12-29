import uuid
from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.db import models as m
from django.utils import timezone

from backend.engine.domain import Position
from backend.infrastructure.queue.models import Leased


class Book(m.Model):
    digest = m.CharField(max_length=80, unique=True)
    object_name = m.CharField(max_length=255, blank=True)
    size = m.PositiveBigIntegerField()
    title = m.TextField(default="正在解析 EPUB")
    author = m.TextField(blank=True)
    cover = m.BinaryField(null=True)
    cover_type = m.CharField(max_length=64, blank=True)
    chapter_count = m.PositiveIntegerField(default=0)
    active_version = m.PositiveIntegerField(default=0)
    orphaned_at = m.DateTimeField(null=True)


class Chapter(m.Model):
    book = m.ForeignKey(Book, on_delete=m.CASCADE)
    number = m.PositiveIntegerField()
    title = m.TextField()
    group_title = m.TextField()
    text = m.TextField()
    length = m.PositiveIntegerField()
    ranges = m.JSONField()
    indexable = m.BooleanField()

    class Meta:
        unique_together = ("book", "number")


class IndexJob(Leased):
    if TYPE_CHECKING:
        book_id: int

    book = m.ForeignKey(Book, on_delete=m.CASCADE)
    version = m.PositiveIntegerField()
    indexed = m.PositiveIntegerField(default=0)
    total = m.PositiveIntegerField(default=0)
    dimension = m.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ("book", "version")
        indexes = [
            m.Index(fields=["version", "created"], condition=m.Q(state="queued"), name="index_queue"),
            m.Index(fields=["version", "lease_until"], condition=m.Q(state="building"), name="index_expiry"),
        ]


class Chunk(m.Model):
    job = m.ForeignKey(IndexJob, on_delete=m.CASCADE)
    number = m.PositiveIntegerField()
    chapter = m.PositiveIntegerField()
    start = m.PositiveIntegerField()
    end = m.PositiveIntegerField()
    text = m.TextField()
    vector = m.BinaryField(null=True)

    class Meta:
        unique_together = ("job", "number")
        indexes = [m.Index(fields=["job", "chapter", "start"])]


class Entry(m.Model):
    if TYPE_CHECKING:
        book_id: int

    id = m.UUIDField(primary_key=True, default=uuid.uuid4)
    user = m.ForeignKey(User, on_delete=m.CASCADE)
    book = m.ForeignKey(Book, on_delete=m.CASCADE)
    created = m.DateTimeField(default=timezone.now)
    chapter = m.PositiveIntegerField(default=0)
    offset = m.PositiveIntegerField(default=0)
    revision = m.PositiveBigIntegerField(default=0)
    removed = m.DateTimeField(null=True)

    @property
    def position(self):
        return Position(self.chapter, self.offset)

    class Meta:
        constraints = [m.UniqueConstraint(fields=["user", "book"], condition=m.Q(removed=None),
                                          name="one_live_entry")]
