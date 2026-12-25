"""三种服务的独立配置、本机调用边界和异常处理。"""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reader.llm import ModelRequestError, Settings, SettingsFile, request_model


class ProviderSettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.env = self.root / ".env"
        self.file = SettingsFile(self.root, self.env)

    def test_switch_preserves_models_and_ignores_legacy_gemini_key(self) -> None:
        self.env.write_text("BOOK_AGENT_GEMINI_API_KEY=unused-secret\n")
        self.file.save({"base_url": "https://example.com/v1", "model": "legacy", "api_key": "old-key"})
        env = self.env.read_bytes()
        self.file.save({"provider": "antigravity", "model": "gemini-test"})
        public = self.file.save({"provider": "codex", "model": "codex-test"})
        for secret in ("old-key", "unused-secret"):
            self.assertNotIn(secret, json.dumps(public))
            self.assertNotIn(secret, self.file.path.read_text())
        saved = SettingsFile(self.root, self.env)
        self.assertEqual(saved.load(), Settings("", "", "codex-test", "codex"))
        self.assertEqual(saved.load("openai"), Settings("https://example.com/v1", "old-key", "legacy"))
        self.assertEqual(saved.load("antigravity"), Settings("", "", "gemini-test", "antigravity"))
        self.assertFalse(saved.save({"provider": "antigravity"})["has_api_key"])
        self.assertEqual(saved.load().model, "")
        self.assertEqual(self.env.read_bytes(), env)

    def test_invalid_profiles_and_unconfigured_keys(self) -> None:
        for bad in ({"provider": "unknown"}, {"provider": "codex", "api_key": "unexpected"},
                    {"provider": "antigravity", "api_key": "unexpected"},
                    {"provider": "antigravity", "model": "test\ninvalid"}):
            with self.assertRaises(ValueError):
                self.file.save(bad)
        self.assertFalse(self.file.path.exists())

    def test_preview_never_shares_key_across_providers_or_hosts(self) -> None:
        self.file.save({"base_url": "https://example.com/v1", "model": "one", "api_key": "key"})
        original = (self.file.path.read_bytes(), self.env.read_bytes())
        self.assertEqual(self.file.preview({"provider": "codex"}).api_key, "")
        self.assertEqual(self.file.preview({"provider": "antigravity"}).api_key, "")
        self.assertEqual(self.file.preview({"base_url": "https://example.org/v1"}).api_key, "")
        self.assertEqual(self.file.preview({"base_url": "https://example.com/v1"}).api_key, "key")
        self.assertEqual((self.file.path.read_bytes(), self.env.read_bytes()), original)


class SDKAdapterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.messages = [{"role": "system", "content": "只读已读内容"},
                         {"role": "user", "content": "旧问题"}, {"role": "assistant", "content": "旧回答"},
                         {"role": "user", "content": "本轮证据"}]

    def test_ephemeral_worker_receives_only_selected_input(self) -> None:
        with patch.dict(os.environ, {"BOOK_AGENT_API_KEY": "other", "GOOGLE_GEMINI_BASE_URL": "http://invalid"}), \
                patch("reader.llm._sdk.subprocess.Popen") as popen:
            worker = popen.return_value.__enter__.return_value
            worker.returncode = 0
            worker.communicate.return_value = ('"回答 [1]"', None)
            result = request_model(Settings(provider="codex"), {"messages": self.messages})
            self.assertEqual(result, {"role": "assistant", "content": "回答 [1]"})
            args = popen.call_args
            self.assertNotIn("google-key", str(args))
            self.assertNotIn("本轮证据", str(args))
            self.assertNotIn("BOOK_AGENT_API_KEY", args.kwargs["env"])
            self.assertNotIn("GOOGLE_GEMINI_BASE_URL", args.kwargs["env"])
            self.assertFalse(Path(args.kwargs["cwd"]).exists())
            payload = json.loads(worker.communicate.call_args.args[0])
            self.assertNotIn("key", payload)
            self.assertEqual(json.loads(payload["prompt"]), self.messages[1:])

    def test_worker_failure_and_timeout_are_sanitized(self) -> None:
        with patch("reader.llm._sdk.subprocess.Popen") as popen, patch("reader.llm._sdk.os.killpg") as kill:
            worker = popen.return_value.__enter__.return_value
            worker.returncode = 3
            worker.communicate.return_value = ("secret", None)
            with self.assertRaisesRegex(ModelRequestError, "codex login"):
                request_model(Settings(provider="codex"), {"messages": self.messages})
            worker.communicate.side_effect = [subprocess.TimeoutExpired("secret", 90), ("", None)]
            with self.assertRaisesRegex(ModelRequestError, "超时"):
                request_model(Settings(provider="codex"), {"messages": self.messages})
            kill.assert_called_once()
