from django.db import models as m
from django.utils import timezone


class Leased(m.Model):
    state = m.CharField(max_length=20, default="queued", db_index=True)
    created = m.DateTimeField(default=timezone.now)
    generation = m.PositiveIntegerField(default=0)
    lease_until = m.DateTimeField(null=True, db_index=True)
    error = m.TextField(blank=True)

    class Meta:
        abstract = True
