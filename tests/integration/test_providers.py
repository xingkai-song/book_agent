import tempfile
from unittest.mock import patch

from backend.models import Limits, Model, PersonalKey, Provider, Turn, Usage
from backend.providers.services import seal
from backend.workers.qa import answer_once
from tests.support import ReaderTestCase


class ProviderTests(ReaderTestCase):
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
        resolver = self.enterContext(patch("backend.infrastructure.llm._public._public_addresses", return_value=addresses))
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
