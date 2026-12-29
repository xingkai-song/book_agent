"""只读核验旧书库。必须明确指定接收账号和 --apply 才会写入。"""
import json
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import numpy as np
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from backend.engine.parsers import parse_epub, split_chapter
from backend.errors import Problem
from backend.application.indexing import chapters_for, parse_timeout
from backend.library.models import Book, Chapter, Chunk, Entry, IndexJob
from backend.accounts.quotas import limits
from backend.library.services import VERSION, check_storage


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("database", type=Path)
        parser.add_argument("--epubs", type=Path)
        parser.add_argument("--owner")
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--trust-bge-m3", action="store_true",
                            help="已确认旧库由相同 BGE-M3 权重生成，逐块核对后复用")
        parser.add_argument("--allow-text-only", action="store_true")

    def handle(self, database, epubs, owner, apply, **options):
        if apply and not owner:
            raise CommandError("请明确指定 --owner")
        user = User.objects.get(username=owner, is_active=True) if owner else None
        sources = {}
        if epubs:
            for path in epubs.glob("*.epub"):
                digest = sha256(path.read_bytes()).hexdigest()
                sources[digest[:32]] = (digest, path)
        failed = 0
        with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            for row in db.execute("SELECT * FROM books"):
                try:
                    self.migrate_one(db, row, sources.get(row["id"]), user, apply, **options)
                except (CommandError, ValueError, RuntimeError, Problem, OSError) as exc:
                    failed += 1
                    self.stderr.write(f'{row["id"]} 未导入，{exc}')
        if failed:
            raise CommandError(f"{failed} 本书未通过核验。")

    def migrate_one(self, db, row, source, user, apply, **options):
        old = row["id"]
        rows = list(db.execute("SELECT * FROM chapters WHERE book_id=? ORDER BY number", (old,)))
        blocks = list(db.execute("SELECT * FROM blocks WHERE book_id=? ORDER BY number", (old,)))
        selected = {b["chapter"] for b in blocks}
        texts = [r["text"] for r in rows]
        checksum = sha256(json.dumps(texts, ensure_ascii=False).encode()).hexdigest()
        digest = "text:" + sha256(f"{getattr(user, 'pk', None)}:{old}:{checksum}".encode()).hexdigest()
        if source:
            digest, path = source
            raw = path.read_bytes()
            if sha256(raw).hexdigest() != digest:
                raise CommandError("原书在核对期间发生改变")
            with parse_timeout():
                parsed = parse_epub(raw)
                chapters = list(chapters_for(None, parsed))
            if [ch.text for ch in chapters] != texts:
                raise CommandError("解析结果与旧版正文不同")
        else:
            chapters = [Chapter(number=r["number"], title=r["title"], group_title=r["group_title"],
                                text=r["text"], length=len(r["text"]), ranges=json.loads(r["paragraph_ranges"]),
                                indexable=r["number"] in selected) for r in rows]
            if row["index_version"] != VERSION or (apply and not options["allow_text_only"]):
                raise CommandError("缺少匹配原书，需核验后提供原件或允许仅迁入同版正文")
        for ch in chapters:
            cursor = 0
            for start, end in ch.ranges:
                if start != cursor or not start <= end <= ch.length:
                    raise CommandError("段落坐标无效")
                cursor = end + 1
            if cursor != ch.length + 1 and ch.length:
                raise CommandError("段落坐标未覆盖正文")
        n, offset = row["progress_chapter"], row["progress_offset"]
        if (len(rows) != row["chapter_count"] or not 0 <= n < len(rows) or not 0 <= offset <= len(texts[n])
                or any(r["number"] != i or json.loads(r["paragraph_ranges"]) != chapters[i].ranges
                       for i, r in enumerate(rows))):
            raise CommandError("目录、段落或已读位置不匹配")
        spans = [(c.number, a, b) for c in (list(filter(lambda c: c.indexable, chapters)) or chapters)
                 for a, b in split_chapter(c.text)]
        reusable = (options["trust_bge_m3"] and row["index_version"] == VERSION
                    and len(spans) == len(blocks) == row["total"] and row["index_state"] == "ready"
                    and all(i == b["number"] and spans[i] == (b["chapter"], b["start"], b["end"])
                            and len(b["vector"] or b"") == 4096
                            and np.isfinite(np.frombuffer(b["vector"], dtype="<f4")).all()
                            for i, b in enumerate(blocks)))
        self.stdout.write(f"{old} 章节 {len(rows)} 正文 {checksum} 进度 {n}/{offset} "
                          f"原书 {bool(source)} 块 {len(spans)} 可复用 {reusable}")
        if not apply:
            return
        size = len(raw) if source else sum(len(t.encode()) for t in texts)
        name = ""
        if source and not Book.objects.filter(digest=digest).exists():
            name = default_storage.save(f"epub/{uuid4().hex}.epub", ContentFile(raw))
        with transaction.atomic():
            limits(user)
            book, new = Book.objects.select_for_update().get_or_create(digest=digest, defaults=dict(
                object_name=name, size=size, title=row["title"], author=row["author"], chapter_count=len(rows),
                cover=row["cover"], cover_type=row["cover_type"] or "", active_version=VERSION if reusable else 0))
            if new:
                for chapter in chapters:
                    chapter.book = book
                Chapter.objects.bulk_create(chapters, batch_size=100)
                job = IndexJob.objects.create(book=book, version=VERSION, state="ready" if reusable else "queued",
                    total=len(spans) if reusable else 0, indexed=len(spans) if reusable else 0,
                    dimension=1024 if reusable else 0)
                if reusable:
                    Chunk.objects.bulk_create([Chunk(job=job, number=i, chapter=c, start=a, end=b,
                        text=texts[c][a:b], vector=blocks[i]["vector"]) for i, (c, a, b) in enumerate(spans)],
                        batch_size=250)
            elif list(Chapter.objects.filter(book=book).order_by("number").values_list("text", flat=True)) != texts:
                raise CommandError("目标书籍尚未解析或坐标不符")
            entry = Entry.objects.filter(user=user, book=book, removed=None).first()
            if not entry:
                check_storage(user, size)
                entry = Entry.objects.create(user=user, book=book, chapter=n, offset=offset,
                                             revision=row["progress_revision"])
                Book.objects.filter(pk=book.pk).update(orphaned_at=None)
        self.stdout.write(f"{old} -> {entry.pk} 接收账号 {user.username} 进度 {entry.chapter}/{entry.offset}")
