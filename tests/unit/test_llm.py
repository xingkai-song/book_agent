# LLM 配置与 OpenAI 兼容客户端单元测试。
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reader.llm import API_KEY_ENV, ModelRequestError, Settings, SettingsFile, public_base_url, request_model
from tests.fixtures import MockModelState, running, start_mock_model_server


class SettingsFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root: Path = Path(self.enterContext(TemporaryDirectory()))
        self.env_path: Path = self.root / ".env"
        self.settings: SettingsFile = SettingsFile(self.root, self.env_path)

    def test_save_keeps_key_on_same_url_and_clears_on_url_change(self) -> None:
        public = self.settings.save({
            "base_url": "https://api.example.com/v1/",
            "model": "gpt-test",
            "api_key": "secret-1",
        })
        self.assertEqual(public["base_url"], "https://api.example.com/v1")
        self.assertTrue(public["has_api_key"])
        self.assertNotIn("recent_count", public)

        # 同地址留空保留旧 Key
        self.settings.save({
            "base_url": "https://api.example.com/v1",
            "model": "gpt-test-2",
            "api_key": "",
        })
        self.assertEqual(self.settings.load().api_key, "secret-1")

        # 切换 Base URL 时清空旧 Key，防止凭据发往新地址
        public_changed = self.settings.save({
            "base_url": "https://other.example.com/v1",
            "model": "gpt-test-2",
            "api_key": "",
        })
        self.assertFalse(public_changed["has_api_key"])
        self.assertEqual(self.settings.load().api_key, "")

    def test_clear_key_and_validation_rules(self) -> None:
        self.settings.save({
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local",
            "api_key": "local-key",
        })
        cleared = self.settings.save({
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local",
            "api_key": "",
            "clear_key": True,
        })
        self.assertFalse(cleared["has_api_key"])

        for bad_url in ("http://remote.example.com/v1", "ftp://localhost/v1", "https://user:pass@example.com/v1"):
            with self.assertRaises(ValueError):
                self.settings.save({"base_url": bad_url, "model": "m", "api_key": "k"})

        with self.assertRaises(ValueError):
            self.settings.save({
                "base_url": "https://api.example.com/v1", "model": "m",
                "api_key": "line1\nline2",
            })

    def test_ignores_legacy_recent_count_and_migrates_key(self) -> None:
        root2: Path = Path(self.enterContext(TemporaryDirectory()))
        (root2 / "settings.json").write_text(json.dumps({
            "base_url": "https://api.example.com/v1",
            "model": "legacy-model",
            "api_key": "legacy-secret",
            "recent_count": 3,
        }))
        migrated: SettingsFile = SettingsFile(root2, root2 / ".env")
        loaded: Settings = migrated.load()
        self.assertEqual(loaded.base_url, "https://api.example.com/v1")
        self.assertEqual(loaded.model, "legacy-model")
        self.assertEqual(loaded.api_key, "legacy-secret")
        self.assertNotIn("api_key", json.loads((root2 / "settings.json").read_text()))
        self.assertIn(API_KEY_ENV, (root2 / ".env").read_text())

        # 下次保存自动清理遗留字段
        migrated.save({"base_url": "https://api.example.com/v1", "model": "new-model", "api_key": ""})
        self.assertNotIn("recent_count", json.loads((root2 / "settings.json").read_text()))

        root3: Path = Path(self.enterContext(TemporaryDirectory()))
        target: Path = root3 / "real_env"
        target.write_text("")
        (root3 / ".env").symlink_to(target)
        with self.assertRaises(ValueError):
            SettingsFile(root3, root3 / ".env").load()


class RequestModelTest(unittest.TestCase):
    def test_public_base_url_rejects_unsafe_and_ambiguous_addresses(self):
        self.assertEqual(public_base_url("https://api.example.org:8443/custom/v1/"),
                         "https://api.example.org:8443/custom/v1")
        for address in ("127.0.0.1", "localhost", "10.1.2.3", "[::1]", "[::ffff:127.0.0.1]", "169.254.169.254",
                        "100.64.0.1", "224.0.0.1", "db", "host.docker.internal", "user:pass@example.org",
                        "example.org:0", "example.org:99999", "example.org#token", "example.org?token",
                        "example.org\\@host", "example.org%2f", "example.org\n", "127.1", "2130706433"):
            with self.subTest(address=address), self.assertRaises(ValueError):
                public_base_url("https://" + address + "/v1")

    def test_byok_blocks_private_dns_answers_and_mixed_results_before_connecting(self):
        config = Settings("https://model.example/v1", "private-key", "m", public_only=True)
        def address(ip):
            return socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443)
        for addresses in ([address("127.0.0.1")], [address("8.8.8.8"), address("192.168.1.2")]):
            with patch("socket.getaddrinfo", return_value=addresses) as lookup, patch("socket.socket.connect") as connect:
                with self.assertRaises(ModelRequestError):
                    request_model(config, {"messages": []})
                lookup.assert_called_once_with("model.example", 443, type=socket.SOCK_STREAM)
                connect.assert_not_called()

    def test_byok_connects_to_checked_ip_with_original_tls_hostname(self):
        config = Settings("https://model.example/v1", "private-key", "m", public_only=True)
        address = socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)
        with (patch("socket.getaddrinfo", return_value=[address]) as lookup,
              patch("socket.socket.connect") as connect,
              patch("ssl.SSLContext.wrap_socket", side_effect=OSError("stop before sending")) as tls):
            with self.assertRaises(ModelRequestError):
                request_model(config, {"messages": []})
            lookup.assert_called_once()
            connect.assert_called_once_with(address[-1])
            self.assertEqual(tls.call_args.kwargs["server_hostname"], "model.example")

    def test_legacy_provider_cannot_start_a_local_process(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for value in ("codex", "antigravity"):
                (root / "settings.json").write_text(json.dumps({"provider": value}))
                with self.assertRaisesRegex(ValueError, "重新选择 API"):
                    SettingsFile(root, root / ".env").load()


    def test_request_model_success_errors_and_no_redirect(self) -> None:
        with self.assertRaises(ValueError):
            request_model(Settings("http://127.0.0.1:1/v1", "", "m"), {"messages": []})

        state: MockModelState = MockModelState()
        state.replies.append({"role": "assistant", "content": "回答完毕"})
        with running(start_mock_model_server(state)) as server:
            url: str = f"http://127.0.0.1:{server.server_port}/v1"
            msg = request_model(Settings(url, "k", "mock-model"), {"messages": [{"role": "user", "content": "hi"}]})
            self.assertEqual(msg["content"], "回答完毕")
            self.assertEqual(state.requests[0]["model"], "mock-model")

            state.status_override = 500
            with self.assertRaises(ModelRequestError):
                request_model(Settings(url, "k", "mock-model"), {"messages": []})

        class RedirectHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_POST(self) -> None:
                self.send_response(302)
                self.send_header("Location", "https://evil.example.com/steal")
                self.end_headers()

        with running(ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)) as redir:
            with self.assertRaises(ModelRequestError):
                request_model(
                    Settings(f"http://127.0.0.1:{redir.server_port}/v1", "k", "m"),
                    {"messages": []},
                )
