import signal
from threading import Event

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from backend.workers.qa import answer_once
from backend.workers.indexing import index_once
from backend.infrastructure.inference.client import RemoteRuntime


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("role", choices=("index", "qa"))
        parser.add_argument("--once", action="store_true")

    def handle(self, role, once, **options):
        if not settings.BGE_TOKEN:
            raise CommandError("需要设置 SHUBAN_BGE_TOKEN")
        if not 1 <= settings.INDEX_BATCH <= 128:
            raise CommandError("建库批次应在 1 到 128 之间")
        runtime = RemoteRuntime(background=role == "index")
        stopping = Event()
        previous = signal.signal(signal.SIGTERM, lambda *_: stopping.set())
        try:
            while not stopping.is_set():
                try:
                    worked = index_once(runtime, stopping=stopping) if role == "index" else answer_once(runtime)
                finally:
                    connections.close_all()
                if once:
                    return
                if not worked:
                    stopping.wait(0.75)
        finally:
            signal.signal(signal.SIGTERM, previous)
