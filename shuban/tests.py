import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.db import connections
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from tests.fixtures import FakeRetrievalRuntime, sample_book
from .answering import answer_once, begin_call, recover
from .indexing import commit_batch, index_once, prepare
from .leases import LostLease, claim
from .models import Book, Chunk, Conversation, Entry, IndexJob, Invite, Limits, Model, PersonalKey, Provider, Turn, Usage
from .providers import seal


@override_settings(SECURE_SSL_REDIRECT=False, KEYRING=Fernet.generate_key().decode(),
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class MultiUserTests(TransactionTestCase):
    def setUp(self):
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(tempfile.TemporaryDirectory())))
        self.alice, self.bob = Client(), Client()
        self.a, self.b = [User.objects.create_user(name) for name in ("alice", "bob")]
        self.alice.force_login(self.a)
        self.bob.force_login(self.b)
        self.runtime = FakeRetrievalRuntime()
        self.provider = Provider.objects.create(name="Test", base_url="https://example.org/v1",
                                                platform=seal("platform-secret"))
        self.model = Model.objects.create(provider=self.provider, name="chat")
        self.file = sample_book("冰与火之歌", with_cover=True)
        self.keys = "/api/me/keys"
        self.calls = []

    def upload(self, client):
        res = client.post("/api/books", self.file, content_type="application/epub+zip")
        self.assertEqual(res.status_code, 202, res.content)
        return "/api/books/" + res.json()["id"]

    def ready(self):
        path = self.upload(self.alice)
        index_once(self.runtime)
        self.assertEqual(self.alice.get(path).json()["index_state"], "ready")
        self.mark(self.alice, path, 0, 1, 3)
        return path

    def mark(self, client, path, revision, chapter, offset):
        return client.put(path + "/progress", {"progress_revision": revision, "chapter": chapter,
                                               "offset": offset}, content_type="application/json")

    def ask(self, path, client=None, **overrides):
        data = dict(question="琼恩去了哪里？", request_id=str(uuid4()), progress_revision=1, source="platform")
        if overrides.get("source", "platform") == "platform":
            data["model_id"] = self.model.pk
        return (client or self.alice).post(path + "/questions", {**data, **overrides},
                                           content_type="application/json")

    def reply(self, config, payload, *, usage):
        self.calls.append((config.api_key, payload["messages"]))
        usage["total_tokens"] = 50
        return {"content": "证据 [1]"}

    def run_answer(self, fn=None):
        with patch("shuban.answering.request_model", side_effect=fn or self.reply):
            self.assertTrue(answer_once(self.runtime))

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

    def test_resume_and_fencing(self):
        path = self.upload(self.alice)
        job = claim(IndexJob.objects.all(), "building")
        prepare(job)
        self.assertGreater(self.alice.get(path).json()["chapter_count"], 0)
        self.assertEqual(self.ask(path).status_code, 409)
        rows = list(Chunk.objects.order_by("number")[:2])
        commit_batch(job, rows, self.runtime.embed([r.text for r in rows]))
        IndexJob.objects.update(lease_until=timezone.now()-timedelta(seconds=1))
        self.runtime.queries.clear()
        index_once(self.runtime)
        self.assertEqual(len(self.runtime.queries), job.total-2)
        with self.assertRaises(LostLease):
            commit_batch(job, rows, self.runtime.embed([r.text for r in rows]))

    def test_idempotence_boundary_and_rewind(self):
        path = self.ready()
        request_id = str(uuid4())
        resp = self.ask(path, request_id=request_id).json()
        self.assertEqual(resp, self.ask(path, request_id=request_id).json())
        self.assertEqual(self.ask(path, request_id=request_id, question="不同").status_code, 409)
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(Usage.objects.count(), 1)
        convo = resp["conversation_id"]
        self.assertEqual(self.ask(path, conversation_id=convo).status_code, 409)
        q = "/api/questions/" + resp["id"]
        self.assertEqual(self.bob.get(q).status_code, 404)
        self.runtime.queries.clear()
        self.run_answer()
        output = self.alice.get(q).json()
        self.assertEqual(output["state"], "completed", output)
        self.assertEqual(Usage.objects.get().debit, 50)
        self.assertEqual(self.calls[0][0], "platform-secret")
        prefix = self.alice.get(path+"/chapters/1").json()["paragraphs"][0]["text"][:3]
        self.assertIn(prefix, self.runtime.queries)
        self.assertNotIn("整整一天", self.calls[0][1][-1]["content"])
        self.ask(path, conversation_id=convo)
        self.run_answer()
        self.assertEqual(len(self.calls[1][1]), 4)
        self.mark(self.alice, path, 1, 0, 1)
        self.mark(self.alice, path, 2, 1, 4)
        self.assertEqual(self.alice.get(q).json()["state"], "cancelled")
        self.assertEqual(self.alice.get("/api/conversations/"+convo).json()["turns"], [])
        self.assertEqual(self.bob.get("/api/conversations/"+convo).status_code, 404)

    def byok(self, client=None, **overrides):
        data = dict(base_url="https://mine.example/v1/", model="vendor/chat", api_key="personal-secret")
        response = (client or self.alice).post(self.keys, {**data, **overrides}, content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn(b"personal-secret", response.content)
        return response.json()

    def test_no_admin_or_platform_budget_needed_for_byok(self):
        path = self.ready()
        Limits.objects.update(platform_tokens=0)
        Model.objects.all().delete()
        Provider.objects.all().delete()
        self.assertEqual(self.alice.get("/api/models").json(), [])
        profile = self.byok()
        self.assertEqual(profile["base_url"], "https://mine.example/v1")
        self.assertEqual(profile["suffix"], "cret")
        self.assertNotIn("personal-secret", PersonalKey.objects.get().ciphertext)
        self.assertEqual(self.alice.get(self.keys).json(), [profile])
        target = dict(source="personal", profile_version=profile["version"])
        self.assertEqual(self.ask(path, **target).status_code, 202)
        self.assertIsNone(Turn.objects.get().model)
        def receive(config, data, *, usage):
            self.assertTrue(config.public_only)
            self.assertEqual((config.base_url, config.model), (profile["base_url"], profile["model"]))
            return self.reply(config, data, usage=usage)
        self.run_answer(receive)
        self.assertEqual(self.calls[0][0], "personal-secret")
        receipt = Usage.objects.get()
        self.assertEqual((receipt.debit, receipt.tokens), (0, 50))
        self.assertEqual((receipt.provider, receipt.model), ("BYOK", "自定义"))

    def test_byok_profile_isolation_and_source_checks(self):
        path = self.ready()
        profile = self.byok()
        url = self.keys + "/" + str(profile["id"])
        version = {"version": profile["version"]}
        self.assertEqual(self.bob.get(self.keys).json(), [])
        for method, route in [(self.bob.put, url), (self.bob.delete, url), (self.bob.post, url+"/test")]:
            self.assertEqual(method(route, version, content_type="application/json").status_code, 404)
        other = self.upload(self.bob)
        self.mark(self.bob, other, 0, 1, 3)
        target = dict(source="personal", profile_version=profile["version"])
        self.assertEqual(self.ask(other, self.bob, **target).status_code, 409)
        self.assertEqual(self.ask(path, model_id=self.model.pk, **target).status_code, 400)
        self.assertEqual(self.ask(path, profile_version=profile["version"]).status_code, 400)
        self.assertEqual(self.ask(path, source="personal", model_id=self.model.pk).status_code, 400)
        self.assertFalse(Usage.objects.exists())
        self.provider.base_url = "https://different.example/v1"
        self.provider.save()
        self.assertEqual(self.alice.get(self.keys).json(), [profile])
        self.assertEqual(self.ask(path, **target).status_code, 202)
        self.run_answer()
        self.assertEqual(self.calls[0][0], "personal-secret")

    def test_personal_key_rotation_and_no_fallback(self):
        path = self.ready()
        profile = self.byok()
        url = self.keys + "/" + str(profile["id"])
        def update(**changes):
            data = {k: profile[k] for k in ("version", "model", "base_url")}
            return self.alice.put(url, {**data, **changes}, content_type="application/json")
        self.assertEqual(update(base_url="https://other.example/v1").status_code, 400)
        self.assertEqual(self.alice.get(self.keys).json(), [profile])
        for changes in ({"model": "new/id"}, {"api_key": "personal-new"},
                        {"base_url": "https://new.example/v1", "api_key": "another-key"}, None):
            old = profile["version"]
            self.assertEqual(self.ask(path, source="personal", profile_version=old).status_code, 202)
            if changes:
                response = update(**changes)
                self.assertEqual(response.status_code, 200, response.content)
                profile = response.json()
                self.assertNotEqual(profile["version"], old)
                self.assertEqual(update(version=old).status_code, 409)
                self.assertEqual(self.alice.post(url+"/test", {"version": old},
                                                content_type="application/json").status_code, 409)
            else:
                self.assertEqual(self.alice.delete(url, {"version": old},
                                                  content_type="application/json").status_code, 200)
            self.run_answer()
            self.assertEqual(self.ask(path, source="personal", profile_version=old).status_code, 409)
        self.ask(path)
        self.provider.base_url = "https://example.com/v1"
        self.provider.save()
        self.run_answer()
        self.assertFalse(self.calls)
        self.assertEqual(Usage.objects.filter(state="released").count(), 5)
        self.assertFalse(self.provider.platform)

    def test_byok_rejects_invalid_settings(self):
        data = dict(base_url="https://mine.example/v1", model="vendor/chat", api_key="personal-secret")
        for changes in ({"model": ""}, {"api_key": ""}, {"base_url": "http://mine.example/v1"},
                        {"base_url": "https://127.0.0.1/v1"}, {"base_url": "https://mine.example/v1?key=secret"},
                        {"base_url": "https://mine.example/v1/chat/completions"}, {"provider": 1}):
            response = self.alice.post(self.keys, {**data, **changes}, content_type="application/json")
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(b"personal-secret", response.content)
        self.assertFalse(PersonalKey.objects.exists())

    def test_late_answer_charged_but_hidden(self):
        path = self.ready()
        self.ask(path)
        def rollback(*args, **kwargs):
            self.mark(self.alice, path, 1, 0, 0)
            self.mark(self.alice, path, 2, 1, 4)
            return self.reply(*args, **kwargs)
        self.run_answer(rollback)
        self.assertTrue(Turn.objects.get().invalid)
        self.assertEqual(Usage.objects.get().debit, 50)
        self.assertIsNone(Turn.objects.get().result)
        self.assertIsNone(Usage.objects.get().staged)

    def test_timeout_or_dead_worker_never_resends(self):
        path = self.ready()
        self.ask(path)
        self.run_answer(TimeoutError())
        self.assertEqual(Turn.objects.get().state, "uncertain")
        self.ask(path)
        task = claim(Turn.objects.all(), "retrieving")
        begin_call(task)
        Turn.objects.update(lease_until=timezone.now()-timedelta(seconds=1))
        self.assertTrue(recover())
        self.assertFalse(answer_once(self.runtime))
        self.assertEqual(Usage.objects.filter(state="uncertain").count(), 2)

    def test_no_evidence_releases_and_quota(self):
        path = self.upload(self.alice)
        index_once(self.runtime)
        self.ask(path, progress_revision=0)
        self.run_answer()
        self.assertTrue(Turn.objects.get().result["missing_evidence"])
        self.assertEqual(Usage.objects.get().debit, 0)
        Limits.objects.update(platform_tokens=0)
        self.assertEqual(self.ask(path, progress_revision=0).status_code, 429)

    def test_staged_response_recovery_avoids_second_call(self):
        path = self.ready()
        self.ask(path)
        with patch("shuban.answering.publish", side_effect=RuntimeError("simulate write interruption")):
            self.run_answer()
        self.assertIsNotNone(Usage.objects.get().staged)
        Turn.objects.update(lease_until=timezone.now()-timedelta(seconds=1))
        self.run_answer()
        self.assertEqual(Turn.objects.get().state, "completed")
        self.assertEqual(Usage.objects.get().debit, 50)
        self.assertEqual(len(self.calls), 1)

    def test_changing_model_and_disabling_provider_cancels_queued_calls(self):
        path = self.ready()
        for obj in (self.model, self.provider):
            self.ask(path)
            obj.enabled = False
            obj.save()
            obj.enabled = True
            obj.save()
            self.run_answer()
        self.assertFalse(self.calls)
        self.assertEqual(Usage.objects.filter(state="released").count(), 2)
        self.assertEqual(self.ask(path, history=[]).status_code, 400)
        self.assertEqual(self.ask(path, base_url="https://example.net").status_code, 400)

    def test_credential_rejection_and_non_disclosure(self):
        from urllib.error import HTTPError
        from http.client import HTTPMessage
        path = self.ready()
        profile = self.byok()
        task = self.ask(path, source="personal", profile_version=profile["version"]).json()
        self.run_answer(HTTPError("https://example.org", 401, "personal-secret", HTTPMessage(), None))
        self.assertEqual(Turn.objects.get().state, "failed")
        self.assertEqual(Usage.objects.get().debit, 0)
        for url in (self.keys, "/api/models", "/api/questions/"+task["id"]):
            self.assertNotIn(b"personal-secret", self.alice.get(url).content)
        self.assertFalse(answer_once(self.runtime))
        self.assertFalse(self.calls)

    def test_rewind_before_send_skips_model_and_advancing_keeps_snapshot(self):
        path = self.ready()
        self.ask(path)
        original = self.runtime.embed
        def rewind(texts):
            self.mark(self.alice, path, 1, 0, 0)
            return original(texts)
        with patch.object(self.runtime, "embed", side_effect=rewind):
            self.run_answer()
        self.assertFalse(self.calls)
        self.assertEqual(Usage.objects.get().state, "released")
        self.mark(self.alice, path, 2, 1, 3)
        task = self.ask(path, progress_revision=3).json()
        self.mark(self.alice, path, 3, 2, 5)
        self.run_answer()
        value = self.alice.get("/api/questions/" + task["id"]).json()
        self.assertEqual(value["result"]["boundary"], dict(chapter=1, offset=3))
        self.assertEqual(value["book"]["progress_revision"], 4)

    def test_parallel_first_question_reserves_only_once(self):
        path = self.ready()
        request_id = str(uuid4())
        def ask(_):
            try:
                reader = Client()
                reader.force_login(self.a)
                return self.ask(path, reader, request_id=request_id).json()["id"]
            finally:
                connections.close_all()
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(ask, range(2))
        self.assertEqual(first, second)
        self.assertEqual(Usage.objects.count(), 1)
        self.assertEqual(Conversation.objects.count(), 1)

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

    def test_https_chat_completions_uses_only_selected_key(self):
        import json
        import os
        from pathlib import Path
        import shutil
        import socket
        import ssl
        import subprocess
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from tests.fixtures import running

        if not shutil.which("openssl"):
            self.skipTest("本机 HTTPS 测试需要 openssl")
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cert = directory / "tls.pem"
        private = directory / "private.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1,DNS:mine.example",
                        "-keyout", str(private), "-out", str(cert)], check=True, capture_output=True)
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.path, self.headers["Authorization"], data))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"choices": [{"message": {"content": "回答 [1]"}}],
                                             "usage": {"total_tokens": 77}}).encode())

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(cert), str(private))
        server.socket = context.wrap_socket(server.socket, server_side=True)
        self.enterContext(running(server))
        self.enterContext(patch.dict(os.environ, {"SSL_CERT_FILE": str(cert), "no_proxy": "127.0.0.1"}))
        self.provider.base_url = f"https://127.0.0.1:{server.server_port}/v1"
        self.provider.platform = seal("new-platform")
        self.provider.save()
        path = self.ready()
        profile = self.byok(self.bob, base_url=f"https://mine.example:{server.server_port}/custom/v1",
                            api_key="reader-secret")
        # 只替换地址解析结果，真实检查 TLS 主机名、请求路径、请求体和 Authorization。
        addresses = socket.getaddrinfo("127.0.0.1", server.server_port, type=socket.SOCK_STREAM)
        resolver = self.enterContext(patch("reader.llm._public._public_addresses", return_value=addresses))
        test = self.bob.post(self.keys + "/" + str(profile["id"]) + "/test",
                             {"version": profile["version"]}, content_type="application/json")
        self.assertEqual(test.status_code, 200, test.content)
        self.assertEqual(calls[0][2]["messages"], [{"role": "user", "content": "Reply OK."}])
        other = self.upload(self.bob)
        self.mark(self.bob, other, 0, 0, 2)
        for client, url, source in [(self.alice, path, "platform"), (self.bob, other, "personal")]:
            params = {"profile_version": profile["version"]} if source == "personal" else {}
            self.assertEqual(self.ask(url, client, source=source, **params).status_code, 202)
            self.assertTrue(answer_once(self.runtime))
            receipt = Usage.objects.get(source=source, purpose="answer")
            self.assertEqual(receipt.tokens, 77)
            self.assertEqual(receipt.debit, 77 if source == "platform" else 0)
        resolver.assert_called_with("mine.example", server.server_port)
        self.assertEqual(resolver.call_count, 2)
        self.assertEqual([r[0] for r in calls], ["/custom/v1/chat/completions", "/v1/chat/completions",
                                                "/custom/v1/chat/completions"])
        self.assertEqual([r[1] for r in calls], ["Bearer reader-secret", "Bearer new-platform", "Bearer reader-secret"])
        self.assertEqual([r[2]["model"] for r in calls], ["vendor/chat", "chat", "vendor/chat"])
        self.assertNotIn("约好", calls[2][2]["messages"][-1]["content"])
        for _, _, data in calls:
            self.assertNotIn("reader-secret", json.dumps(data))

    def test_expired_retriever_cannot_release_a_reclaimed_reservation(self):
        from .answering import stage
        path = self.ready()
        self.ask(path)
        stale = claim(Turn.objects.all(), "retrieving")
        Turn.objects.update(lease_until=timezone.now()-timedelta(seconds=1))
        current = claim(Turn.objects.all(), "retrieving")
        with self.assertRaises(LostLease):
            stage(stale, {"answer": "过期结果"}, {})
        self.assertEqual(Usage.objects.get().state, "reserved")
        self.assertEqual(current.generation, stale.generation + 1)

    def test_worker_shutdown_requeues_only_after_committed_batch(self):
        from threading import Event
        stopping = Event()
        path = self.upload(self.alice)
        original = self.runtime.embed
        def stop(texts):
            stopping.set()
            return original(texts)
        with override_settings(INDEX_BATCH=2), patch.object(self.runtime, "embed", side_effect=stop):
            index_once(self.runtime, stopping=stopping)
        state = self.alice.get(path).json()
        self.assertEqual((state["indexed"], state["index_state"]), (2, "queued"))
        self.runtime.queries.clear()
        index_once(self.runtime)
        self.assertEqual(len(self.runtime.queries), state["total"]-2)
