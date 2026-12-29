"""PostgreSQL 集成测试共享的双账号、书架和本地模型替身。"""
import tempfile
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.test import Client, TransactionTestCase, override_settings

from backend.providers.models import Model, Provider
from backend.providers.services import seal
from backend.workers.indexing import index_once
from backend.workers.qa import answer_once
from tests.fixtures import FakeRetrievalRuntime, sample_book


@override_settings(SECURE_SSL_REDIRECT=False, KEYRING=Fernet.generate_key().decode(),
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ReaderTestCase(TransactionTestCase):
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
        with patch("backend.application.model_calls.request_model", side_effect=fn or self.reply):
            self.assertTrue(answer_once(self.runtime))
