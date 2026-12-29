from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from backend.infrastructure.inference.runtime import ModelRuntime
from backend.infrastructure.inference.server import serve


class Command(BaseCommand):
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--models", type=Path, default=Path("models"))
        parser.add_argument("--device", choices=["cpu", "mps"])

    def handle(self, host, models, device, **options):
        if not settings.BGE_TOKEN:
            raise CommandError("需要设置 SHUBAN_BGE_TOKEN")
        serve(ModelRuntime(models, device), (host, 8091))
