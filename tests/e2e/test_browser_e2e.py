# 真实浏览器端到端测试：通过 playwright-cli 驱动真实 Chromium，覆盖上传、索引轮询、打标、多轮追问、引用回跳、进度回退截断、新对话重置及窄屏抽屉。
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import numpy.typing as npt

from reader.library import Position, Store
from reader.llm import SettingsFile
from reader.retrieval import IndexWorker
from reader.strategies import create_strategy
from reader.web import ReaderServer
from tests.fixtures import (
    FakeRetrievalRuntime, MockModelState, running, sample_book, start_mock_model_server,
)


class BrowserE2ETest(unittest.TestCase):
    def setUp(self) -> None:
        if not shutil.which("playwright-cli"):
            self.skipTest("需要安装 playwright-cli 才可运行浏览器端到端测试。")
        self.work_dir: Path = Path(self.enterContext(TemporaryDirectory()))
        self.data_dir: Path = self.work_dir / "data"
        self.env_path: Path = self.work_dir / ".env"
        self.store: Store = Store(self.data_dir)
        self.settings: SettingsFile = SettingsFile(self.data_dir, self.env_path)
        self.runtime: FakeRetrievalRuntime = FakeRetrievalRuntime()
        self.worker: IndexWorker = IndexWorker(self.store, self.runtime, batch_size=4)
        self.model_state: MockModelState = MockModelState()
        self.model_server: ThreadingHTTPServer = self.enterContext(
            running(start_mock_model_server(self.model_state))
        )
        answers = create_strategy("base", self.store, self.settings, self.runtime)
        self.reader: ReaderServer = self.enterContext(running(ReaderServer(
            ("127.0.0.1", 0), self.store, self.settings, self.worker, answers,
        )))
        self.worker.start()
        self.addCleanup(self.worker.close)
        self.session: str = f"book-e2e-{uuid4().hex[:8]}"
        self.base_url: str = f"http://127.0.0.1:{self.reader.server_port}"
        self.model_url: str = f"http://127.0.0.1:{self.model_server.server_port}/v1"

    def _pw(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["playwright-cli", f"-s={self.session}", *args],
            cwd=self.work_dir,
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )

    def _run_pw_code(self, script_name: str, js_code: str) -> dict[str, object]:
        script_path: Path = self.work_dir / script_name
        script_path.write_text(js_code, encoding="utf-8")
        proc: subprocess.CompletedProcess[str] = self._pw("run-code", f"--filename={script_path}")
        if proc.returncode != 0:
            self.fail(f"playwright-cli 执行失败 ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        marker: str = "### Result\n"
        self.assertIn(marker, proc.stdout, f"未在输出中找到 ### Result:\n{proc.stdout}")
        result_line: str = proc.stdout.split(marker, 1)[1].splitlines()[0]
        return json.loads(result_line)

    def test_ai_settings_connection_switch_and_ask(self) -> None:
        self.settings.save({"base_url": self.model_url, "model": "legacy", "api_key": "legacy-key"})
        book = self.store.import_book(sample_book())
        self.store.mark(book["id"], Position(1, 0))
        self.worker.wake()
        opened = self._pw("open", self.base_url)
        self.addCleanup(self._pw, "close")
        self.assertEqual(opened.returncode, 0, opened.stderr)
        with patch("reader.llm._client.request_sdk", side_effect=[
            {"content": "OK"}, {"content": "求救暗号 [1]。"}, {"content": "OK"},
        ]) as sdk:
            res = self._run_pw_code("providers.js", """async page => {
              const provider = page.locator('#ai-provider');
              const model = page.locator('#model-name');
              const key = page.locator('#api-key');
              const open = async () => {
                await page.locator('#settings-button').click();
                await provider.waitFor();
              };
              const save = async () => {
                await page.locator('#save-settings').click();
                await provider.waitFor({state:'hidden'});
              };
              const check = async () => {
                await page.locator('#test-connection').click();
                await page.locator('#settings-status', {hasText:'连接成功'}).waitFor();
              };
              await open();
              await key.fill('do-not-reuse');
              await provider.selectOption('codex');
              const hidden = await key.isHidden() && await page.locator('#base-url').isHidden();
              await model.fill('codex-test');
              await check();
              const unchanged = await page.evaluate(async () => (await (await fetch('/api/settings')).json()).provider);
              await save();
              await page.reload();
              await page.locator('.book-open').click();
              await page.locator('#index-status', {hasText:'索引已就绪'}).waitFor();
              await page.locator('#question').fill('灯塔意味着什么？');
              await page.locator('#question').press('Enter');
              await page.locator('.inline-source').waitFor();
              await page.setViewportSize({width:390, height:844});
              await open();
              const restored = [await provider.inputValue(), await model.inputValue()];
              await provider.selectOption('antigravity');
              const empty = await key.inputValue();
              const cliHidden = await key.isHidden() && await page.locator('#base-url').isHidden();
              const hint = await page.locator('#provider-hint').innerText();
              await model.fill('gemini-test');
              await check();
              const fits = await page.locator('#settings-dialog').evaluate(el => el.scrollWidth <= el.clientWidth);
              await save();
              await open();
              const gemini = [await provider.inputValue(), await model.inputValue(), await key.inputValue()];
              await provider.selectOption('openai');
              const legacy = [await model.inputValue(), await key.inputValue(), await page.locator('#base-url').inputValue()];
              return {hidden, cliHidden, hint, unchanged, restored, empty, fits, gemini, legacy};
            }""")
        self.assertTrue(res["hidden"])
        self.assertTrue(res["cliHidden"])
        self.assertIn("agy login", str(res["hint"]))
        self.assertTrue(res["fits"])
        self.assertEqual(res["unchanged"], "openai")
        self.assertEqual(res["restored"], ["codex", "codex-test"])
        self.assertEqual(res["empty"], "")
        self.assertEqual(res["gemini"], ["antigravity", "gemini-test", ""])
        self.assertEqual(res["legacy"], ["legacy", "", self.model_url])
        self.assertEqual([c.args[0].provider for c in sdk.call_args_list], ["codex", "codex", "antigravity"])
        self.assertEqual([c.args[0].api_key for c in sdk.call_args_list], ["", "", ""])
        for index in (0, 2):
            self.assertNotIn("灯塔", str(sdk.call_args_list[index].args[1]))
        evidence = json.loads(sdk.call_args_list[1].args[1]["messages"][-1]["content"])
        self.assertIn("灯塔", evidence["recent_passages"][0]["text"])
        self.assertNotIn("title", evidence["recent_passages"][0])
        self.assertEqual(self.settings.load().provider, "antigravity")
        self.assertEqual(self.settings.load("openai").api_key, "legacy-key")

    def test_failed_index_retry_and_duplicate_upload_after_reload(self) -> None:
        # 第一批已落库，第二批中断。通过阅读页重试，检查已完成部分没有再编码。
        path = self.work_dir / "retry.epub"
        path.write_bytes(sample_book("重试与续读"))
        opened = self._pw("open", self.base_url)
        self.addCleanup(self._pw, "close")
        self.assertEqual(opened.returncode, 0, opened.stderr)
        embed = self.runtime.embed
        with patch.object(self.runtime, "embed") as encoder:
            def fail_second_batch(texts: list[str]) -> npt.NDArray[np.float32]:
                if encoder.call_count == 2:
                    raise FileNotFoundError("测试用向量模型暂不可用")
                return embed(texts)

            encoder.side_effect = fail_second_batch
            with self.assertLogs("reader.retrieval", level="ERROR"):
                res = self._run_pw_code("retry.js", """async page => {
                  const file = 'retry.epub';
                  const upload = page.locator('#book-file');
                  await upload.setInputFiles(file);
                  await page.locator('.book-open').click();
                  await page.locator('#index-status .retry').waitFor({ timeout: 10000 });
                  const disabled = await page.locator('#question').isDisabled();
                  const failed = await page.locator('#index-status').innerText();
                  await page.locator('#index-status .retry').click();
                  await page.locator('#index-status', { hasText: '索引已就绪' }).waitFor({ timeout: 10000 });
                  const enabled = await page.locator('#question').isEnabled();

                  await page.locator('#next-chapter').click();
                  const p = page.locator('#chapter-text p', { hasText: '信使' });
                  await p.waitFor();
                  await page.locator('#mark-toggle').click();
                  await p.click({ position: { x: 40, y: 12 } });
                  await page.locator('.read-marker').waitFor({ state: 'attached' });
                  const position = await page.locator('#read-position').innerText();
                  await page.reload();
                  await page.locator('.book-open').waitFor();
                  await upload.setInputFiles(file);
                  await page.locator('#upload-status', { hasText: '已加入书架' }).waitFor();
                  const count = await page.locator('.book-open').count();
                  await page.locator('.book-open').click();
                  await page.locator('.read-marker').waitFor({ state: 'attached' });
                  return { disabled, failed, enabled, position, count,
                    restored: await page.locator('#read-position').innerText() };
                }""")
        self.assertIs(res["disabled"], True)
        self.assertIn("4 / 12", str(res["failed"]))
        self.assertIs(res["enabled"], True)
        self.assertIn("已读至第 2 节", str(res["position"]))
        self.assertEqual(res["restored"], res["position"])
        self.assertEqual(res["count"], 1)
        self.assertEqual(len(self.runtime.queries), 12)
        self.assertEqual(len(set(self.runtime.queries)), 12)

    def test_conversations_are_isolated_by_book_and_reset_on_reload(self) -> None:
        for title in ("北渡口", "南渡口"):
            book = self.store.import_book(sample_book(title))
            self.store.mark(book["id"], Position(1, 0))
        self.worker.wake()
        self.settings.save({"base_url": self.model_url, "model": "mock-reader", "api_key": "mock-key"})
        self.model_state.replies.extend([{"content": "甲书回答 [1]"}, {"content": "乙书回答 [1]"}])
        opened = self._pw("open", self.base_url)
        self.addCleanup(self._pw, "close")
        self.assertEqual(opened.returncode, 0, opened.stderr)
        res = self._run_pw_code("two_books.js", """async page => {
          const answers = page.locator('.answer-copy');
          const open = async title => {
            await page.locator('.book-open', { hasText: title }).click();
            await page.locator('#chapter-text p').first().waitFor();
            await page.locator('#index-status', { hasText: '索引已就绪' }).waitFor();
            return answers.allTextContents();
          };
          const ask = async question => {
            await page.locator('#question').fill(question);
            await page.locator('#question').press('Enter');
            await answers.first().waitFor();
            await page.locator('#home-button').click();
          };
          await open('北渡口');
          await ask('甲书的问题');
          const before = await open('南渡口');
          await ask('乙书的问题');
          const restored = await open('北渡口');
          await page.reload();
          return { before, restored, refreshed: await open('北渡口') };
        }""")
        self.assertEqual(res["before"], [])
        self.assertEqual(res["restored"], ["甲书回答 [1]"])
        self.assertEqual(res["refreshed"], [])
        self.assertEqual(len(self.model_state.requests), 2)
        self.assertNotIn("甲书", json.dumps(self.model_state.requests[1], ensure_ascii=False))

    def test_pending_answer_and_drafts_follow_their_book(self) -> None:
        for title in ("甲书", "乙书"):
            book = self.store.import_book(sample_book(title))
            self.store.mark(book["id"], Position(1, 0))
        self.worker.wake()
        self.settings.save({"base_url": self.model_url, "model": "mock", "api_key": "mock"})
        self.model_state.replies.append({"content": "甲书回答 [1]"})
        opened = self._pw("open", self.base_url)
        self.addCleanup(self._pw, "close")
        self.assertEqual(opened.returncode, 0, opened.stderr)
        result = self._run_pw_code("switch.js", """async page => {
          const errors = [];
          page.on('pageerror', error => errors.push(String(error)));
          const open = async title => {
            await page.locator('.book-open', {hasText: title}).click();
            await page.locator('#index-status', {hasText: '索引已就绪'}).waitFor();
          };
          const home = () => page.locator('#home-button').click();
          const question = page.locator('#question');
          const answers = page.locator('.answer-copy');
          let release;
          const pending = new Promise(resolve => { release = resolve; });
          await page.route('**/ask', async route => {
            const response = await route.fetch();
            await pending;
            await route.fulfill({response});
          }, {times: 1});
          await open('甲书');
          await question.fill('甲书的问题');
          await question.press('Enter');
          await page.locator('.answer-question').waitFor();
          await home();
          await open('乙书');
          await question.fill('乙书草稿');
          await home();
          await open('甲书');
          const waiting = await page.locator('.answer-question').allTextContents();
          await home();
          await open('乙书');
          const received = page.waitForResponse('**/ask');
          release();
          await received;
          const draft = await question.inputValue();
          const wrong = await answers.count();
          await home();
          await open('甲书');
          await page.locator('#ask-submit:enabled').waitFor();
          return {waiting, draft, wrong, answers: await answers.allTextContents(), errors};
        }""")
        self.assertEqual(result, {
            "waiting": ["甲书的问题"], "draft": "乙书草稿", "wrong": 0,
            "answers": ["甲书回答 [1]"], "errors": [],
        })

    def test_reupload_replaces_obsolete_index_and_keeps_progress(self) -> None:
        raw = sample_book()
        (self.work_dir / "legacy.epub").write_bytes(raw)
        book = self.store.import_book(raw)
        self.store.mark(book["id"], Position(1, 3))
        with self.store.connect() as db:
            db.execute("UPDATE books SET index_state='outdated', index_version=1, indexed=total")
            db.execute("UPDATE blocks SET vector=x'00'")
        opened = self._pw("open", self.base_url)
        self.addCleanup(self._pw, "close")
        self.assertEqual(opened.returncode, 0, opened.stderr)
        res = self._run_pw_code("legacy.js", """async page => {
          await page.locator('.book-state', { hasText: '重新上传同一份 EPUB' }).waitFor();
          await page.locator('.book-open').click();
          await page.locator('#index-status', { hasText: '索引需要更新' }).waitFor();
          const blocked = await page.locator('#question').isDisabled();
          await page.locator('#chapter-title', { hasText: '第 2 章' }).waitFor();
          await page.locator('#home-button').click();
          await page.locator('#book-file').setInputFiles('legacy.epub');
          await page.locator('.book-state', { hasText: '索引已就绪' }).waitFor({ timeout: 10000 });
          await page.locator('.book-open').click();
          await page.locator('#index-status', { hasText: '索引已就绪' }).waitFor();
          await page.locator('.read-marker').waitFor({ state: 'attached' });
          return { blocked, enabled: await page.locator('#question').isEnabled(),
            position: await page.locator('#read-position').innerText() };
        }""")
        self.assertTrue(res["blocked"])
        self.assertTrue(res["enabled"])
        self.assertIn("第 2 节 · 第 3 字", str(res["position"]))
        self.assertEqual(len(self.store.books()), 1)
        self.assertEqual(len(self.runtime.queries), book["total"])

    def test_two_tabs_sync_rewind_and_missed_change_preserves_draft(self) -> None:
        book = self.store.import_book(sample_book())
        self.store.mark(book["id"], Position(0, 3))
        self.worker.wake()
        self.settings.save({"base_url": self.model_url, "model": "mock-reader", "api_key": "mock-key"})
        self.model_state.replies.append({"content": "收到纸条 [11]。"})
        opened = self._pw("open", self.base_url)
        self.addCleanup(self._pw, "close")
        self.assertEqual(opened.returncode, 0, opened.stderr)
        res = self._run_pw_code("tabs.js", """async page => {
          const other = await page.context().newPage();
          await other.goto(page.url());
          for (const tab of [page, other]) {
            await tab.locator('.book-open').click();
            await tab.locator('#chapter-text p').first().waitFor();
            await tab.locator('#index-status', { hasText: '索引已就绪' }).waitFor();
          }
          const mark = async (chapter, text) => {
            await other.locator('#toc-list button[data-chapter="' + chapter + '"]').click();
            await other.locator('#chapter-title', { hasText: '第 ' + (chapter + 1) + ' 章' }).waitFor();
            await other.locator('#mark-toggle').click();
            await other.locator('#chapter-text p').last().click({ position: { x: 60, y: 12 } });
            await page.locator('#read-position', { hasText: text }).waitFor({ timeout: 5000 });
          };
          await mark(10, '第 11 节');
          const unchanged = await page.locator('#chapter-title').innerText();
          const q = page.locator('#question');
          await q.fill('收到什么？');
          const sent = page.waitForRequest('**/ask');
          await q.press('Enter');
          const request = await sent;
          await page.locator('.answer-copy').waitFor();
          const count = await page.locator('.evidence-entry').count();
          await mark(0, '第 1 节');
          await page.locator('.ask-note', { hasText: '已回退' }).waitFor();
          const cleared = await page.locator('.answer-copy').count();
          // 绕过浏览器广播模拟错过的写入，发问时必须在服务端拦截。
          await q.fill('保留这条草稿');
          await page.request.post(request.url().replace('/ask', '/progress'), {
            data: { chapter: 2, offset: 4 }
          });
          await q.press('Enter');
          await page.locator('.ask-error', { hasText: '已读位置已变化' }).waitFor({ timeout: 5000 });
          return { unchanged, count, cleared, chapter: request.postDataJSON().boundary.chapter,
            draft: await q.inputValue(), position: await page.locator('#read-position').innerText() };
        }""")
        self.assertEqual(res["unchanged"], "第 1 章")
        self.assertEqual(res["chapter"], 10)
        self.assertEqual(res["count"], 11)
        self.assertEqual(res["cleared"], 0)
        self.assertEqual(res["draft"], "保留这条草稿")
        self.assertIn("第 3 节 · 第 4 字", str(res["position"]))
        self.assertEqual(len(self.model_state.requests), 1)

    def test_answer_anchor_collapsed_evidence_and_grouped_citations(self) -> None:
        book = self.store.import_book(sample_book())
        self.store.mark(book["id"], Position(10, 26))
        self.worker.wake()
        self.settings.save({"base_url": self.model_url, "model": "mock-reader", "api_key": "mock-key"})
        answer = "线索 [1,2,2] [1，3] [5-8, 10] [11,99] [3-1] [1-999999999]。"
        self.model_state.replies.extend([{"content": answer}, {"content": "长回答。" * 300}, {"content": "追问的答案"}])
        opened = self._pw("open", self.base_url)
        self.addCleanup(self._pw, "close")
        self.assertEqual(opened.returncode, 0, opened.stderr)
        res = self._run_pw_code("answers.js", """async page => {
          await page.setViewportSize({ width: 1280, height: 720 });
          await page.locator('.book-open').click();
          await page.locator('#index-status', { hasText: '索引已就绪' }).waitFor();
          const q = page.locator('#question');
          const ask = async message => { await q.fill(message); await q.press('Enter'); };
          const answers = page.locator('.answer-copy');
          const visibleStart = el => {
            const panel = el.closest('#ask-result').getBoundingClientRect();
            const top = el.getBoundingClientRect().top;
            return top >= panel.top && top + 35 < panel.bottom;
          };
          await ask('发生了什么？');
          await answers.first().waitFor();
          const desktop = await answers.first().evaluate(visibleStart);
          const buttons = page.locator('.inline-source');
          const labels = await buttons.allTextContents();
          const copy = await answers.first().textContent();
          const folded = await page.locator('.evidence-list').evaluate(el => !el.open);
          const count = await page.locator('.evidence-entry').count();
          await page.locator('.evidence-list > summary').click();
          await page.locator('.evidence-entry > summary').first().click();
          await page.locator('.evidence-entry p').first().waitFor();
          await page.getByRole('button', { name: '[7]', exact: true }).click();
          await page.locator('#chapter-title', { hasText: '第 7 章' }).waitFor();
          await page.locator('mark.cited-text').first().waitFor();
          await page.locator('#return-to-reading').click();
          await page.setViewportSize({ width: 390, height: 844 });
          await page.locator('#ask-toggle').click();
          await ask('继续');
          await answers.nth(1).waitFor();
          const mobile = await answers.nth(1).evaluate(visibleStart);
          const open = await page.locator('.evidence-entry').first().evaluate(el => el.open);
          const panel = page.locator('#ask-result');
          await page.route('**/ask', async route => {
            await panel.evaluate(el => { el.scrollTop = 0; });
            await route.continue();
          });
          await ask('最后一个问题');
          await answers.nth(2).waitFor();
          return { desktop, mobile, labels, copy, count, folded, open,
            top: await panel.evaluate(el => el.scrollTop) };
        }""")
        self.assertTrue(res["desktop"])
        self.assertTrue(res["mobile"])
        self.assertTrue(res["folded"])
        self.assertTrue(res["open"])
        self.assertEqual(res["top"], 0)
        self.assertEqual(res["count"], 11)
        self.assertEqual(res["labels"], [f"[{i}]" for i in (1, 2, 1, 3, 5, 6, 7, 8, 10, 11)])
        self.assertIn("[99] [3-1] [1-999999999]", str(res["copy"]))
        self.assertEqual(self.model_state.requests[1]["messages"][2]["content"], answer)

    def test_full_reading_multiturn_and_citation_journey_in_real_browser(self) -> None:
        epub_path: Path = self.work_dir / "north_ferry.epub"
        epub_path.write_bytes(sample_book("北渡口", with_cover=True))

        self.model_state.replies.extend([
            {"content": "灯塔是约定好的求救暗号 [1]，沈岚收到纸条后朝北渡口改道 [11]。"},
            {"content": "灯塔是父亲和沈岚约好的求救暗号 [1]。"},
            {"content": "当前只读到第一章，灯塔是约好的求救暗号 [1]。"},
        ])

        opened = self._pw("open", self.base_url)
        self.assertEqual(opened.returncode, 0, opened.stderr)
        try:
            js: str = f"""async page => {{
              const errors = [];
              page.on('pageerror', err => errors.push(String(err)));

              // 1. 验证空书架并上传 EPUB
              await page.locator('#empty-shelf').waitFor({{ state: 'visible' }});
              await page.locator('#book-file').setInputFiles({json.dumps(str(epub_path))});
              await page.locator('#upload-status').waitFor({{ state: 'visible' }});
              await page.locator('.book-card .book-title', {{ hasText: '北渡口' }}).waitFor({{ state: 'visible' }});

              // 2. 等待轮询至索引已就绪，打开书籍进入阅读页
              await page.locator('.book-card .progress-caption', {{ hasText: '索引已就绪' }}).waitFor({{ timeout: 10000 }});
              await page.locator('.book-open').click();
              await page.locator('#reader').waitFor({{ state: 'visible' }});
              await page.locator('#toc-list button[data-chapter="10"]').click();
              await page.locator('#chapter-title', {{ hasText: '第 11 章' }}).waitFor({{ state: 'visible' }});

              // 3. 在设置弹窗填写 Mock LLM 服务，确认不再存在 #recent-count
              await page.locator('#settings-button').click();
              await page.locator('#settings-dialog').waitFor({{ state: 'visible' }});
              const recentInputCount = await page.locator('#recent-count').count();
              await page.locator('#base-url').fill({json.dumps(self.model_url)});
              await page.locator('#model-name').fill('mock-reader');
              await page.locator('#api-key').fill('mock-key');
              await page.locator('#settings-form button[type="submit"]').click();
              await page.locator('#settings-dialog').waitFor({{ state: 'hidden' }});

              // 4. 在第 11 章正文中标记已读位置（触发真实字符偏移计算）
              await page.locator('#mark-toggle').click();
              const p11 = page.locator('#chapter-text p').last();
              const rect = await p11.evaluate(el => {{
                const range = document.createRange();
                const textNode = el.firstChild;
                const text = textNode.textContent || '';
                const idx = text.indexOf('未读密信');
                range.setStart(textNode, idx);
                range.setEnd(textNode, idx + 1);
                const r = range.getBoundingClientRect();
                return {{ x: r.left + 1, y: r.top + r.height / 2 }};
              }});
              await page.mouse.click(rect.x, rect.y);
              await page.locator('#chapter-text .read-marker').waitFor({{ state: 'attached' }});
              const posText = await page.locator('#read-position').textContent();

              // 5. 第 1 轮提问：验证答案、行内引用按钮和检索详情
              const q = page.locator('#question');
              await q.fill('她为什么改道？');
              await q.press('Enter');
              await page.locator('.ask-turn').first().waitFor({{ state: 'visible', timeout: 10000 }});
              const inlineCount = await page.locator('.inline-source').count();
              await page.locator('.trace-details > summary').first().click();
              const traceSummary = await page.locator('.trace-details > summary').first().textContent();

              // 6. 点击行内引用 [1] 跳回第 1 章并高亮原文，然后点返回阅读位置
              await page.locator('.inline-source', {{ hasText: '[1]' }}).first().click();
              await page.locator('#chapter-title', {{ hasText: '第 1 章' }}).waitFor({{ state: 'visible' }});
              await page.locator('mark.cited-text').first().waitFor({{ state: 'visible' }});
              const cited = (await page.locator('mark.cited-text').allTextContents()).join(' ');
              await page.locator('#return-to-reading').click();
              await page.locator('#chapter-title', {{ hasText: '第 11 章' }}).waitFor({{ state: 'visible' }});

              // 7. 第 2 轮连续追问：验证多轮对话流保留两轮
              await q.fill('是谁约定的？');
              await q.press('Enter');
              await page.locator('.ask-turn').nth(1).waitFor({{ state: 'visible', timeout: 10000 }});
              const turnCountAfterFollowup = await page.locator('.ask-turn').count();

              // 8. 回退已读位置到第 1 章末尾，验证越界对话作废提示
              await page.locator('#toc-list button[data-chapter="0"]').click();
              await page.locator('#chapter-title', {{ hasText: '第 1 章' }}).waitFor({{ state: 'visible' }});
              await page.locator('#mark-toggle').click();
              const p1 = page.locator('#chapter-text p').last();
              const rect1 = await p1.evaluate(el => {{
                const range = document.createRange();
                const textNode = el.firstChild;
                const text = textNode.textContent || '';
                const idx = Math.max(0, text.length - 1);
                range.setStart(textNode, idx);
                range.setEnd(textNode, text.length);
                const r = range.getBoundingClientRect();
                return {{ x: r.left + 1, y: r.top + r.height / 2 }};
              }});
              await page.mouse.click(rect1.x, rect1.y);
              await page.locator('.ask-note', {{ hasText: '已读位置已回退' }}).waitFor({{ state: 'visible' }});
              const rewindNote = await page.locator('.ask-note').textContent();

              // 9. 新进度下再次提问，然后点击「新对话」清空会话
              await q.fill('这里说了什么？');
              await q.press('Enter');
              await page.locator('.ask-turn').first().waitFor({{ state: 'visible', timeout: 10000 }});
              await page.locator('#ask-reset').click();
              const turnCountAfterReset = await page.locator('.ask-turn').count();

              return {{
                recentInputCount, posText, inlineCount, traceSummary, cited,
                turnCountAfterFollowup, rewindNote, turnCountAfterReset, errors,
              }};
            }}"""
            res = self._run_pw_code("journey.js", js)
            self.assertEqual(res["recentInputCount"], 0)
            self.assertIn("已读至第 11 节", str(res["posText"]))
            self.assertEqual(res["inlineCount"], 2)
            self.assertIn("工具调用 2 次", str(res["traceSummary"]))
            self.assertIn("求救暗号", str(res["cited"]))
            self.assertEqual(res["turnCountAfterFollowup"], 2)
            self.assertEqual(res["rewindNote"], "已读位置已回退。请按当前进度重新提问。")
            self.assertEqual(res["turnCountAfterReset"], 0)
            self.assertEqual(len(self.model_state.requests), 3)
            # 第 2 轮请求应携带第 1 轮问答历史
            second_messages = self.model_state.requests[1]["messages"]
            self.assertEqual(second_messages[1], {"role": "user", "content": "她为什么改道？"})
            self.assertEqual(res["errors"], [])
        finally:
            self._pw("close")

    def test_error_draft_recovery_and_mobile_drawer_interaction(self) -> None:
        book = self.store.import_book(sample_book("移动端测试"))
        self.store.claim_job()
        self.store.save_batch(book["id"], 0, [b"\x00\x00\x80\x3f"] * book["total"])
        self.store.mark(book["id"], Position(1, 0))
        self.settings.save({
            "base_url": self.model_url,
            "model": "mock-reader",
            "api_key": "mock-key",
        })
        self.model_state.status_override = 500

        opened = self._pw("open", self.base_url)
        self.assertEqual(opened.returncode, 0, opened.stderr)
        try:
            js: str = """async page => {
              const errors = [];
              page.on('pageerror', err => errors.push(String(err)));

              await page.locator('.book-open').click();
              await page.locator('#reader').waitFor({ state: 'visible' });

              // 上游 500 -> 502 错误气泡 + 草稿恢复
              await page.locator('#question').fill('会失败的问题');
              await page.locator('#ask-submit').click();
              await page.locator('.ask-error').waitFor({ state: 'visible', timeout: 10000 });
              const recoveredDraft = await page.locator('#question').inputValue();
              const errorBubble = await page.locator('.ask-error').textContent();

              // 窄屏响应式抽屉与 Escape 关闭
              await page.setViewportSize({ width: 390, height: 844 });
              await page.locator('#toc-toggle').click();
              await page.locator('#drawer-scrim').waitFor({ state: 'visible' });
              const tocOpen = await page.locator('#toc').evaluate(el => el.classList.contains('is-open'));
              await page.keyboard.press('Escape');
              await page.locator('#drawer-scrim').waitFor({ state: 'hidden' });
              const tocClosed = await page.locator('#toc').evaluate(el => !el.classList.contains('is-open'));

              return { recoveredDraft, errorBubble, tocOpen, tocClosed, errors };
            }"""
            res = self._run_pw_code("mobile_and_error.js", js)
            self.assertEqual(res["recoveredDraft"], "会失败的问题")
            self.assertIn("HTTP 500", str(res["errorBubble"]))
            self.assertIs(res["tocOpen"], True)
            self.assertIs(res["tocClosed"], True)
            self.assertEqual(res["errors"], [])
        finally:
            self._pw("close")
