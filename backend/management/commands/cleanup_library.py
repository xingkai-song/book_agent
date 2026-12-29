"""清理过期的移除记录及未引用对象，默认只列出数量。"""
from datetime import timedelta
from pathlib import PurePosixPath
import re

from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from backend.billing.models import Usage
from backend.library.models import Book, Entry, IndexJob


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, required=True)
        parser.add_argument("--apply", action="store_true")

    def handle(self, days, apply, **options):
        if days < 1:
            raise CommandError("请设置至少一天的保留期。")
        cutoff = timezone.now() - timedelta(days=days)
        count = entries = objects = 0
        for pk in Book.objects.filter(orphaned_at__lt=cutoff).values_list("pk", flat=True):
            with transaction.atomic():
                book = Book.objects.select_for_update(skip_locked=True).filter(pk=pk, orphaned_at__lt=cutoff).first()
                if not book or Entry.objects.filter(book=book, removed=None).exists():
                    continue
                if IndexJob.objects.filter(book=book, state="building", lease_until__gt=timezone.now()).exists():
                    continue
                if Usage.objects.filter(turn__conversation__entry__book=book, state="sending").exists():
                    continue
                count += 1
                if apply:
                    book.delete()
        removed = Entry.objects.filter(removed__lt=cutoff).exclude(conversation__turn__calls__state="sending")
        entries = removed.count()
        if apply:
            removed.delete()
        try:
            _, files = default_storage.listdir("epub")
        except FileNotFoundError:
            files = []
        for filename in files:
            if not re.fullmatch(r"[0-9a-f]{32}\.epub", filename):
                continue
            name = str(PurePosixPath("epub", filename))
            if default_storage.get_modified_time(name) < cutoff and not Book.objects.filter(object_name=name).exists():
                objects += 1
                if apply:
                    default_storage.delete(name)
        self.stdout.write(f"执行 {apply}，无主书籍 {count}，过期条目 {entries}，无引用对象 {objects}")
