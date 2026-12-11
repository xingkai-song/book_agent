# 真实浏览器端到端测试：通过 playwright-cli 驱动真实 Chromium，覆盖上传、索引轮询、打标、多轮追问、引用回跳、进度回退截断、新对话重置及窄屏抽屉。
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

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
