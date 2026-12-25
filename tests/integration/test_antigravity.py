"""在真实子进程中验证 agy 的命令行与流式协议，不使用外部账号或网络。"""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reader.llm import ModelRequestError, Settings, request_model


class AntigravityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cli = self.root / "agy"
        self.enterContext(patch.dict(os.environ, {
            "PATH": str(self.root) + os.pathsep + os.environ["PATH"],
            "GEMINI_API_KEY": "private", "BOOK_AGENT_API_KEY": "private", "AGY_ADC_AUTH": "true",
        }))
        self.settings = Settings(provider="antigravity")
        self.payload = {"messages": [
            {"role": "system", "content": "只读原文"},
            {"role": "user", "content": "旧问题"},
            {"role": "assistant", "content": "旧回答"},
            {"role": "user", "content": "本轮证据 [1] 蓝色。"},
        ]}

    def _stub(self, body: str) -> None:
        self.cli.write_text("#!/usr/bin/env python3\nimport json, os, sys\nfrom pathlib import Path\n" + body)
        self.cli.chmod(0o700)

    def test_uses_local_login_and_only_final_response(self) -> None:
        self._stub("""
event = json.loads(sys.stdin.read())
Path(__file__).with_name("record").write_text(json.dumps({
    "args": sys.argv[1:], "input": event, "cwd": os.getcwd(), "home": os.environ["HOME"],
    "leaks": [k for k in ("GEMINI_API_KEY","BOOK_AGENT_API_KEY","AGY_ADC_AUTH") if k in os.environ],
}))
print(json.dumps({"event":"init"}))
print(json.dumps({"event":"step_update","step_update":{"step_type":"agent_response","text_delta":"中间结果"}}))
print(json.dumps({"event":"result","result":{"status":"SUCCESS","response":"蓝色 [1]"}}))
""")
        for model in ("", "gemini-4-hydrogen-low"):
            result = request_model(Settings(provider="antigravity", model=model), self.payload)
            self.assertEqual(result["content"], "蓝色 [1]")
            record = json.loads((self.root / "record").read_text())
            args = record["args"]
            self.assertNotIn("本轮证据", str(args))
            self.assertNotIn("--continue", args)
            self.assertIn("--sandbox", args)
            self.assertIn("--disable-slash-commands", args)
            self.assertIn("read_file(*)", json.loads(args[args.index("--settings")+1])["permissions"]["deny"])
            self.assertEqual("--model" in args, bool(model))
            if model:
                self.assertEqual(args[args.index("--model")+1], model)
            self.assertEqual(record["leaks"], [])
            self.assertEqual(record["home"], os.environ["HOME"])
            self.assertFalse(Path(record["cwd"]).exists())
            event = record["input"]
            self.assertEqual(event["event"], "user")
            for expected in ("只读原文", "旧问题", "旧回答", "本轮证据"):
                self.assertIn(expected, event["message"]["content"])

    def test_login_failure_and_untrusted_output(self) -> None:
        for output, message in [
            ("print('login required secret', file=sys.stderr); sys.exit(1)", "agy login"),
            ("print('invalid secret')", "格式"),
            ("print(json.dumps({'event':'result','result':{'status':'ERROR','response':'secret'}}))", "失败"),
            ("print(json.dumps({'event':'step_update','step_update':{'step_type':'tool'}}))", "外部工具"),
        ]:
            self._stub(output)
            with self.assertRaisesRegex(ModelRequestError, message) as failure:
                request_model(self.settings, self.payload)
            self.assertNotIn("secret", str(failure.exception))
        with patch("shutil.which", return_value=None), self.assertRaisesRegex(ModelRequestError, "找不到"):
            request_model(self.settings, self.payload)
