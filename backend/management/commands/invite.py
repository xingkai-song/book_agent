import secrets
from datetime import timedelta
from hashlib import sha256

from django.core.management.base import BaseCommand
from django.utils import timezone

from backend.accounts.models import Invite


class Command(BaseCommand):
    help = "生成一个七天内有效的一次性邀请码"

    def handle(self, **options):
        code = secrets.token_urlsafe(24)
        Invite.objects.create(digest=sha256(code.encode()).hexdigest(), expires=timezone.now()+timedelta(days=7))
        self.stdout.write(code)
