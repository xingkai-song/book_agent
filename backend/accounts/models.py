from django.contrib.auth.models import User
from django.db import models as m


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
