"""通过本机 Chromium 和 Django 实例验证完整阅读流程。数据库使用 Django 临时测试库。"""
from contextlib import nullcontext
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from django.apps import apps

if not apps.ready:
    raise unittest.SkipTest("请使用 SHUBAN_LOCAL=1 python manage.py test tests.e2e 运行。")

from django.conf import settings
from django.contrib.auth.models import User
from django.db import connections
from django.test import LiveServerTestCase, override_settings

from backend.workers.qa import answer_once
from backend.workers.indexing import index_once
from backend.models import Model, Provider, Usage
from backend.providers.services import seal
from tests.fixtures import FakeRetrievalRuntime, sample_book


@unittest.skipIf(settings.TLS or not shutil.which("playwright-cli"), "需要本地模式及 playwright-cli")
@override_settings(KEYRING=Fernet.generate_key().decode())
class BrowserE2ETest(LiveServerTestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(MEDIA_ROOT=self.work / "private"))
        for name in ["alice", "bob"]:
            User.objects.create_user(name, password="test password!")
        provider = Provider.objects.create(name="测试供应商", base_url="https://example.org/v1",
                                           platform=seal("platform-test"))
        Model.objects.create(provider=provider, name="test-model")
        self.calls = []
        self.stop = Event()
        self.pause = Event()
        self.runtime = FakeRetrievalRuntime()
        self.enterContext(patch("backend.application.indexing.parse_timeout", nullcontext))
        self.enterContext(patch("backend.application.model_calls.request_model", self.reply))
        self.enterContext(patch("backend.providers.services.request_model", self.reply))
        worker = Thread(target=self.work_loop, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(self.stop.set)
        self.session = "backend-" + uuid4().hex[:10]
        self.addCleanup(self.pw, "close")
        self.epub = self.work / "ice.epub"
        self.epub.write_bytes(sample_book("冰与火之歌", with_cover=True))
        self.pw("open", self.live_server_url)

    def work_loop(self):
        try:
            while not self.stop.wait(.08):
                index_once(self.runtime)
                if not self.pause.is_set():
                    answer_once(self.runtime)
        finally:
            connections.close_all()

    def reply(self, config, data, *, usage=None):
        self.calls.append((config.api_key, data["messages"]))
        if usage is not None:
            usage["total_tokens"] = 20
        return {"content": "请查看原文 [1]。"}

    def pw(self, *args):
        result = subprocess.run(["playwright-cli", "-s="+self.session, *args], cwd=self.work,
                                capture_output=True, text=True, timeout=65)
        self.assertEqual(result.returncode, 0, result.stdout[-1000:] + result.stderr[-500:])
        return result.stdout

    def run_js(self, body):
        script = self.work / "test.js"
        script.write_text("""async page => {
          page.setDefaultTimeout(10000);
          const login = async name => {
            await page.getByLabel('用户名').fill(name);
            await page.getByLabel('密码').fill('test password!');
            await page.getByRole('button', {name:'登录',exact:true}).click();
            await page.locator('#shelf, [role=alert]').first().waitFor();
            if (await page.locator('[role=alert]').count()) throw new Error(await page.locator('[role=alert]').innerText());
          };
          const upload = async () => {
            await page.locator('#book-file').setInputFiles(""" + json.dumps(str(self.epub)) + """);
            await page.getByText('索引已就绪').first().waitFor();
          };
          const read = async () => {
            await page.locator('.book-open').first().click();
            await page.locator('#chapter-text p').first().waitFor();
          };
          const mark = async n => {
            await page.locator('#toc-list button[data-chapter="'+n+'"]').click();
            await page.locator('#chapter-title',{hasText:'第 '+(n+1)+' 章'}).waitFor();
            await page.locator('#mark-toggle').click();
            await page.locator('#chapter-text p').last().click({position:{x:85,y:12}});
            await page.locator('#chapter-text .read-marker').waitFor({state:'attached'});
          };
          const ask = async text => {
            await page.locator('#question').fill(text);
            await page.locator('#question').press('Enter');
          };
          """ + body + "}\n")
        result = self.pw("run-code", "--filename="+str(script))
        self.assertIn("### Result\n", result, result[-1500:])
        return json.loads(result.split("### Result\n", 1)[1].splitlines()[0])

    def test_read_cite_restore_and_change_account(self):
        result = self.run_js("""
          await login('alice'); await upload(); await upload(); await read(); await mark(2);
          await ask('琼恩去了哪里？');
          await page.locator('.inline-source').first().click();
          await page.locator('mark.cited-text').first().waitFor();
          await page.locator('#return-to-reading').click();
          await ask('为什么？');
          await page.locator('.ask-turn').nth(1).waitFor();
          await page.reload(); await read();
          await page.locator('.ask-turn').nth(1).waitFor();
          const count = await page.locator('.ask-turn').count();
          await page.locator('.trace-details > summary').first().click();
          await page.locator('.trace-search').first().waitFor();
          await page.locator('#ask-reset').click();
          await page.locator('.ask-turn').first().waitFor({state:'hidden'});
          await page.locator('.history-select').selectOption({index:1});
          await page.locator('.ask-turn').nth(1).waitFor();
          await mark(0);
          await page.locator('.ask-turn').first().waitFor({state:'hidden'});
          await page.locator('#settings-button').click();
          await page.getByText('退出登录').click();
          await login('bob');
          await page.locator('#empty-shelf').waitFor();
          await upload(); await read();
          return {count, turns:await page.locator('.ask-turn').count(),
                  position:await page.locator('#read-position').innerText()};
        """)
        self.assertEqual(result, dict(count=2, turns=0, position="尚未标记已读位置"))
        self.assertEqual(len(self.calls[1][1]), 4)

    def test_personal_key_and_mobile(self):
        Model.objects.all().delete()
        Provider.objects.all().delete()
        result = self.run_js("""
          await login('alice'); await upload(); await read(); await mark(1);
          await page.locator('#settings-button').click();
          await page.setViewportSize({width:390,height:844});
          await page.getByLabel('Base URL').fill('https://mine.example/v1');
          await page.getByLabel('模型 ID').fill('custom/chat');
          await page.getByLabel('个人 API Key').fill('personal-test');
          await page.getByText('保存并测试',{exact:true}).click();
          await page.getByText('连接成功。').waitFor();
          await page.getByText('应用设置').click();
          await page.reload(); await read();
          await page.locator('#ask-toggle').click();
          await page.locator('.model-choice',{hasText:'custom/chat'}).waitFor();
          await ask('守夜人');
          await page.locator('.inline-source').first().click();
          await page.locator('mark.cited-text').first().waitFor();
          return {source:await page.locator('.model-choice').textContent(),
                  saved:await page.evaluate(()=>JSON.stringify(localStorage).includes('personal-test'))};
        """)
        self.assertEqual(result["source"], "mine.example · custom/chat · BYOK")
        self.assertFalse(result["saved"])
        self.assertEqual([c[0] for c in self.calls], ["personal-test", "personal-test"])
        self.assertEqual(Usage.objects.filter(debit=0).count(), 2)

    def test_pending_refresh_and_rewind(self):
        self.pause.set()
        self.assertTrue(self.run_js("""
          await login('alice'); await upload(); await read(); await mark(2);
          await ask('琼恩'); await page.getByText('正在排队…').waitFor();
          await page.reload(); await read(); await page.getByText('正在排队…').waitFor();
          await mark(0);
          await page.locator('#question:enabled').waitFor();
          return await page.locator('#mark-toggle').isEnabled();
        """))
        self.pause.clear()
        self.assertEqual(self.calls, [])
        self.assertEqual(Usage.objects.get().state, "released")

    def test_lost_first_response_and_duplicate_upload_restore(self):
        result = self.run_js("""
          await login('alice'); await upload(); await read(); await mark(1);
          const ids = [];
          await page.route('**/questions', async route => {
            ids.push(route.request().postDataJSON().request_id);
            if (ids.length === 1) {
              await route.fetch();
              await route.abort('failed');
            } else await route.continue();
          });
          await ask('为什么？');
          await page.locator('.ask-turn').first().waitFor();
          const pos = await page.locator('#read-position').innerText();
          await page.locator('#home-button').click();
          await upload();
          await page.reload();
          await read();
          await page.locator('.ask-turn').first().waitFor();
          return {same: ids.length === 2 && ids[0] === ids[1],
                  restored: pos === await page.locator('#read-position').innerText()};
        """)
        self.assertEqual(result, {"same": True, "restored": True})
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(Usage.objects.count(), 1)

    def test_index_outage_allows_reading_and_retry(self):
        with patch.object(self.runtime, "embed", side_effect=OSError("offline")):
            self.assertTrue(self.run_js("""
              await login('alice');
              await page.locator('#book-file').setInputFiles(""" + json.dumps(str(self.epub)) + """);
              await page.getByText('索引建立失败').waitFor();
              await read();
              return await page.locator('#question').isDisabled();
            """))
        self.assertTrue(self.run_js("""
          await page.locator('.retry').click();
          await page.getByText('索引已就绪').waitFor();
          await page.locator('#question:enabled').waitFor();
          return await page.locator('#question').isEnabled();
        """))
