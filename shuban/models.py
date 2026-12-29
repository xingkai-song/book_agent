import uuid
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models as m, transaction
from django.utils import timezone

from reader.library import Position


class Invite(m.Model):
    digest = m.CharField(max_length=64, unique=True)
    expires = m.DateTimeField()
    used_by = m.OneToOneField(User, null=True, on_delete=m.SET_NULL)
    used_at = m.DateTimeField(null=True)


class Limits(m.Model):
    user = m.OneToOneField(User, on_delete=m.CASCADE)
    uploads_per_day = m.PositiveIntegerField(default=10)
    storage_mb = m.PositiveIntegerField(default=512)
    questions_per_day = m.PositiveIntegerField(default=100)
    concurrent = m.PositiveIntegerField(default=2)
    platform_tokens = m.PositiveIntegerField(default=200000)

    def __str__(self):
        return self.user.username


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


class Leased(m.Model):
    state = m.CharField(max_length=20, default="queued", db_index=True)
    created = m.DateTimeField(default=timezone.now)
    generation = m.PositiveIntegerField(default=0)
    lease_until = m.DateTimeField(null=True, db_index=True)
    error = m.TextField(blank=True)

    class Meta:
        abstract = True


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


class Provider(m.Model):
    name = m.CharField(max_length=100, unique=True)
    base_url = m.URLField(max_length=500)
    enabled = m.BooleanField(default=True)
    revision = m.UUIDField(default=uuid.uuid4, editable=False)
    platform = m.TextField(blank=True, editable=False)
    platform_version = m.UUIDField(default=uuid.uuid4, editable=False)

    def clean(self):
        url = urlsplit(self.base_url)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.query or url.fragment or "\\" in self.base_url):
            raise ValidationError("供应商必须使用不含凭据、查询参数和片段的 HTTPS 地址。")
        self.base_url = self.base_url.rstrip("/")

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.clean()
        kwargs.pop("update_fields", None)
        if self.pk:
            old = Provider.objects.select_for_update().get(pk=self.pk)
            if old.base_url != self.base_url:
                if old.platform == self.platform:
                    self.platform = ""
            if (old.base_url, old.enabled) != (self.base_url, self.enabled):
                self.revision = uuid.uuid4()
            if old.platform != self.platform:
                self.platform_version = uuid.uuid4()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Model(m.Model):
    if TYPE_CHECKING:
        provider_id: int

    provider = m.ForeignKey(Provider, on_delete=m.PROTECT)
    name = m.CharField(max_length=200)
    enabled = m.BooleanField(default=True)
    revision = m.UUIDField(default=uuid.uuid4, editable=False)

    def save(self, *args, **kwargs):
        self.revision = uuid.uuid4()
        if kwargs.get("update_fields"):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"revision"}
        super().save(*args, **kwargs)

    class Meta:
        unique_together = ("provider", "name")


class PersonalKey(m.Model):
    """一组独立的 BYOK 配置。地址、模型或密钥变化时都更换版本。"""
    user = m.ForeignKey(User, on_delete=m.CASCADE)
    base_url = m.URLField(max_length=500)
    model = m.CharField(max_length=200)
    version = m.UUIDField(default=uuid.uuid4, unique=True)
    ciphertext = m.TextField()
    suffix = m.CharField(max_length=4)


class Conversation(m.Model):
    if TYPE_CHECKING:
        entry_id: uuid.UUID

    id = m.UUIDField(primary_key=True, default=uuid.uuid4)
    entry = m.ForeignKey(Entry, on_delete=m.CASCADE)
    updated = m.DateTimeField(default=timezone.now)


PENDING = ("queued", "retrieving", "generating")


class Turn(Leased):
    id = m.UUIDField(primary_key=True, default=uuid.uuid4)
    user = m.ForeignKey(User, on_delete=m.CASCADE)
    conversation = m.ForeignKey(Conversation, on_delete=m.CASCADE)
    request_id = m.UUIDField()
    fingerprint = m.CharField(max_length=64)
    question = m.TextField()
    chapter = m.PositiveIntegerField()
    offset = m.PositiveIntegerField()
    revision = m.PositiveBigIntegerField()
    index_version = m.PositiveIntegerField()
    # 平台模式引用目录。BYOK 只通过 user 和 key_version 定位个人配置。
    model = m.ForeignKey(Model, null=True, on_delete=m.PROTECT)
    model_version = m.UUIDField(null=True)
    provider_version = m.UUIDField(null=True)
    key_version = m.UUIDField()
    source = m.CharField(max_length=10)
    result = m.JSONField(null=True)
    invalid = m.BooleanField(default=False)
    finished = m.DateTimeField(null=True)

    @property
    def position(self):
        return Position(self.chapter, self.offset)

    class Meta:
        unique_together = ("user", "request_id")
        constraints = [m.UniqueConstraint(fields=["conversation"], condition=m.Q(state__in=PENDING),
                                          name="one_pending_turn")]


class Usage(m.Model):
    if TYPE_CHECKING:
        turn_id: uuid.UUID | None

    id = m.UUIDField(primary_key=True, default=uuid.uuid4)
    turn = m.OneToOneField(Turn, null=True, on_delete=m.SET_NULL)
    purpose = m.CharField(max_length=16, default="answer")
    user = m.ForeignKey(User, on_delete=m.PROTECT)
    created = m.DateTimeField(default=timezone.now)
    provider = m.CharField(max_length=100)
    model = m.CharField(max_length=200)
    source = m.CharField(max_length=10)
    key_version = m.UUIDField()
    state = m.CharField(max_length=20, default="reserved")
    debit = m.PositiveBigIntegerField(default=0)
    tokens = m.PositiveBigIntegerField(null=True)
    sent = m.DateTimeField(null=True)
    # 响应已验收后先落库，随后可重放提交，永不重发上游请求。
    staged = m.JSONField(null=True)
