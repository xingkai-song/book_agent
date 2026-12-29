from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
from unittest.mock import patch

from django.db import connections
from django.test import Client
from django.utils import timezone

from backend.models import Book, Entry, IndexJob, Invite, Limits
from backend.workers.indexing import index_once
from tests.support import ReaderTestCase


class AccountAndShelfTests(ReaderTestCase):
    def test_auth_invitation_and_csrf(self):
        c = Client(enforce_csrf_checks=True)
        self.assertEqual(c.get("/api/books").status_code, 401)
        self.assertEqual(c.get("/api/me").status_code, 401)
        Invite.objects.create(digest=sha256(b"invite").hexdigest(), expires=timezone.now()+timedelta(days=1))
        url = "/api/auth/register"
        body = dict(username="reader", password="new-reader-2026!", invite="invite")
        self.assertEqual(c.post(url, body, content_type="application/json").status_code, 403)
        c.defaults["HTTP_X_CSRFTOKEN"] = c.cookies["csrftoken"].value
        self.assertEqual(c.post(url, body, content_type="application/json").status_code, 200)
        self.assertEqual(c.get("/api/books").json(), [])
        c.defaults["HTTP_X_CSRFTOKEN"] = c.cookies["csrftoken"].value
        c.post("/api/auth/logout")
        self.assertEqual(c.get("/api/books").status_code, 401)
        self.assertEqual(c.post(url, body, content_type="application/json").status_code, 400)

    def test_concurrent_import_and_ownership(self):
        def upload(c):
            try:
                return self.upload(c)
            finally:
                connections.close_all()
        with ThreadPoolExecutor(2) as pool:
            a, b = list(pool.map(upload, [self.alice, self.bob]))
        self.assertNotEqual(a, b)
        self.assertEqual(Book.objects.count(), 1)
        self.assertEqual(IndexJob.objects.count(), 1)
        index_once(self.runtime)
        self.assertEqual(self.mark(self.alice, a, 0, 1, 2).status_code, 200)
        self.assertEqual(self.mark(self.alice, a, 0, 0, 0).json()["code"], "progress_changed")
        self.assertEqual(self.upload(self.alice), a)
        self.assertEqual(self.alice.get(a).json()["progress_offset"], 2)
        for suffix in ("", "/status", "/cover", "/chapters/0", "/conversations"):
            self.assertEqual(self.bob.get(a+suffix).status_code, 404)
        self.assertEqual(self.bob.delete(a).status_code, 404)
        self.assertEqual(self.bob.get(b).json()["progress_offset"], 0)
        self.alice.delete(a)
        self.assertEqual(self.alice.get(a).status_code, 404)
        self.assertEqual(self.bob.get(b+"/chapters/0").status_code, 200)

    def test_purge_rechecks_live_associations(self):
        from django.core.files.storage import default_storage
        from django.core.management import call_command
        from io import StringIO
        path = self.ready()
        other = self.upload(self.bob)
        book = Book.objects.get()
        self.alice.delete(path)
        old = timezone.now()-timedelta(days=10)
        Entry.objects.filter(user=self.a).update(removed=old)
        call_command("cleanup_library", days=7, apply=True, stdout=StringIO())
        self.assertTrue(default_storage.exists(book.object_name))
        self.assertEqual(self.bob.get(other).status_code, 200)
        self.bob.delete(other)
        Book.objects.update(orphaned_at=old)
        with patch.object(default_storage, "get_modified_time", return_value=old):
            call_command("cleanup_library", days=7, apply=True, stdout=StringIO())
        self.assertFalse(Book.objects.exists())
        self.assertFalse(default_storage.exists(book.object_name))

    def test_over_quota_and_active_user_only(self):
        Limits.objects.create(user=self.a, storage_mb=0)
        r = self.alice.post("/api/books", self.file, content_type="application/epub+zip")
        self.assertEqual(r.status_code, 429)
        self.assertFalse(Book.objects.exists())
        Limits.objects.update(storage_mb=10)
        self.ready()
        self.assertEqual(self.alice.get("/api/books", HTTP_X_READER=str(self.b.pk)).status_code, 401)
        self.assertIn("no-store", self.alice.get("/api/books")["Cache-Control"])
