import uuid
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models as m, transaction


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
