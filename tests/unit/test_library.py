# 书库模块单元测试：EPUB 2/3 解析、封面、分块算法、SQLite 存储、边界截断与并发进度锁。
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
import unittest
from zipfile import ZipFile

from reader.library import (
    Block, BookContents, BookFormatError, BookStatus, ChapterBody,
    Paragraph, Position, ProgressLocked, Store, UnknownBook,
)
from reader.library._epub import parse_epub, split_chapter
from tests.fixtures import PNG_1X1, sample_book


def _epub3_multi_anchor_book() -> bytes:
    buf: BytesIO = BytesIO()
    with ZipFile(buf, "w") as zf:
        zf.writestr("META-INF/container.xml", '<container><rootfile full-path="OEBPS/content.opf"/></container>')
        zf.writestr("OEBPS/content.opf", """
            <package xmlns="http://www.idpf.org/2007/opf" version="3.0">
              <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
                <dc:title>合集卷</dc:title><dc:creator>作者甲</dc:creator>
              </metadata>
              <manifest>
                <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
                <item id="ch" href="text/part1.xhtml" media-type="application/xhtml+xml"/>
              </manifest>
              <spine><itemref idref="nav"/><itemref idref="ch"/></spine>
            </package>
        """)
        zf.writestr("OEBPS/nav.xhtml", """
            <html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
              <body><nav epub:type="toc"><ol>
                <li><span>第一卷</span><ol>
                  <li><a href="text/part1.xhtml#s1">序幕</a></li>
                  <li><a href="text/part1.xhtml#s2">风起</a></li>
                </ol></li>
              </ol></nav></body>
            </html>
        """)
        zf.writestr("OEBPS/text/part1.xhtml", """
            <html xmlns="http://www.w3.org/1999/xhtml">
              <head><style>p{color:red}</style></head>
              <body>
                <p>引子段落。</p>
                <h2 id="s1">序幕</h2><p>第一段正文<ruby>汉<rt>kan</rt></ruby>字。</p>
                <h2 id="s2">风起</h2><p>第二段正文。</p>
              </body>
            </html>
        """)
    return buf.getvalue()


def _epub2_ncx_book() -> bytes:
    buf: BytesIO = BytesIO()
    with ZipFile(buf, "w") as zf:
        zf.writestr("META-INF/container.xml", '<container><rootfile full-path="book.opf"/></container>')
        zf.writestr("book.opf", """
            <package>
              <metadata><title>旧版书</title><creator>作者乙</creator></metadata>
              <manifest>
                <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
                <item id="c1" href="c1.html" media-type="text/html"/>
              </manifest>
              <spine toc="ncx"><itemref idref="c1"/></spine>
            </package>
        """)
        zf.writestr("toc.ncx", """
            <ncx><navMap>
              <navPoint id="g1"><navLabel><text>上篇</text></navLabel><content src="c1.html"/>
                <navPoint id="p1"><navLabel><text>开端</text></navLabel><content src="c1.html"/></navPoint>
              </navPoint>
            </navMap></ncx>
        """)
        zf.writestr("c1.html", "<html><body><p>开端正文。</p></body></html>")
    return buf.getvalue()


class EpubParserTest(unittest.TestCase):
    def test_epub3_nav_grouping_and_multi_anchor_split(self) -> None:
        book = parse_epub(_epub3_multi_anchor_book())
        self.assertEqual(book.title, "合集卷")
        self.assertEqual(book.author, "作者甲")
        # 文件开头无锚点，使用全文首个 heading（"序幕"）作为首节兜底标题，随后按 #s1 和 #s2 拆成三节
        self.assertEqual(len(book.chapters), 3)
        self.assertEqual([c.title for c in book.chapters], ["序幕", "序幕", "风起"])
        self.assertEqual(book.chapters[1].group, "第一卷")
        # 注音 <rt> 应被跳过
        self.assertIn("汉字", "".join(book.chapters[1].paragraphs))
        self.assertNotIn("kan", "".join(book.chapters[1].paragraphs))

    def test_epub2_ncx_and_cover_extraction(self) -> None:
        book2 = parse_epub(_epub2_ncx_book())
        self.assertEqual(book2.chapters[0].title, "开端")
        self.assertEqual(book2.chapters[0].group, "上篇")

        covered = parse_epub(sample_book(with_cover=True))
        self.assertEqual(covered.cover, PNG_1X1)
        self.assertEqual(covered.cover_type, "image/png")

    def test_invalid_or_empty_epub_raises_book_format_error(self) -> None:
        with self.assertRaises(BookFormatError):
            parse_epub(b"not a zip file")
        buf: BytesIO = BytesIO()
        with ZipFile(buf, "w") as zf:
            zf.writestr("META-INF/container.xml", '<container><rootfile full-path="book.opf"/></container>')
            zf.writestr("book.opf", "<package><metadata><title>空书</title></metadata><manifest></manifest><spine></spine></package>")
        with self.assertRaises(BookFormatError):
            parse_epub(buf.getvalue())

    def test_split_chapter_is_contiguous_and_non_overlapping(self) -> None:
        text: str = ("这是一段用于切分测试的正文句子。" * 50)
        spans: list[tuple[int, int]] = list(split_chapter(text))
        self.assertGreater(len(spans), 1)
        self.assertEqual(spans[0][0], 0)
        self.assertEqual(spans[-1][1], len(text))
        for prev, curr in zip(spans, spans[1:]):
            self.assertEqual(prev[1], curr[0])
            self.assertLess(curr[0], curr[1])

    def test_front_matter_and_toc_excluded_from_indexable_while_preserved_in_chapters(self) -> None:
        buf: BytesIO = BytesIO()
        with ZipFile(buf, "w") as zf:
            zf.writestr("META-INF/container.xml", '<container><rootfile full-path="book.opf"/></container>')
            zf.writestr("book.opf", """
                <package>
                  <metadata><title>长篇小说</title><creator>作者丙</creator></metadata>
                  <manifest>
                    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
                    <item id="p0" href="title.html" media-type="text/html"/>
                    <item id="p1" href="preface.html" media-type="text/html"/>
                    <item id="p2" href="tocpage.html" media-type="text/html"/>
                    <item id="p3" href="ch1.html" media-type="text/html"/>
                    <item id="p4" href="mid_toc.html" media-type="text/html"/>
                    <item id="p5" href="ch2.html" media-type="text/html"/>
                  </manifest>
                  <spine toc="ncx">
                    <itemref idref="p0"/><itemref idref="p1"/><itemref idref="p2"/>
                    <itemref idref="p3"/><itemref idref="p4"/><itemref idref="p5"/>
                  </spine>
                  <guide>
                    <reference type="toc" title="目录" href="tocpage.html"/>
                    <reference type="text" title="Start" href="ch1.html"/>
                  </guide>
                </package>
            """)
            zf.writestr("toc.ncx", """
                <ncx><navMap>
                  <navPoint id="n1"><navLabel><text>出版说明</text></navLabel><content src="preface.html"/></navPoint>
                  <navPoint id="n2"><navLabel><text>目录</text></navLabel><content src="tocpage.html"/></navPoint>
                  <navPoint id="n3"><navLabel><text>第一回</text></navLabel><content src="ch1.html"/></navPoint>
                  <navPoint id="n4"><navLabel><text>第二回</text></navLabel><content src="ch2.html"/></navPoint>
                </navMap></ncx>
            """)
            zf.writestr("title.html", "<html><body><h1>书名页</h1><p>长篇小说</p></body></html>")
            zf.writestr("preface.html", "<html><body><h1>出版说明</h1><p>这是一段长达数十字的出版背景介绍。</p></body></html>")
            zf.writestr(
                "tocpage.html",
                "<html><body><h1>目录</h1>"
                "<p><a href='preface.html'>出版说明</a></p>"
                "<p><a href='ch1.html'>第一回 相遇</a></p>"
                "<p><a href='ch2.html'>第二回 终局揭晓</a></p>"
                "</body></html>",
            )
            zf.writestr("ch1.html", "<html><body><h1>第一回</h1><p>清晨雾气很重，两人首次相遇。</p></body></html>")
            # 书中途插入的纯链接目录页（无 <guide type="toc"> 且标题非"目录"），靠高站内链接占比识别并排除
            zf.writestr(
                "mid_toc.html",
                "<html><body><h2>分卷索引</h2>"
                "<p><a href='ch1.html'>卷一</a></p><p><a href='ch2.html'>卷二</a></p>"
                "<p><a href='ch1.html'>第一节</a></p><p><a href='ch2.html'>第二节</a></p>"
                "<p><a href='ch2.html'>终章剧透</a></p>"
                "</body></html>",
            )
            zf.writestr("ch2.html", "<html><body><h1>第二回</h1><p>终局真相在这一回彻底揭晓。</p></body></html>")

        book = parse_epub(buf.getvalue())
        self.assertEqual([c.indexable for c in book.chapters], [False, False, False, True, False, True])

        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            status = store.import_book(buf.getvalue())
            # 全部 6 个章节仍保留在目录与章节接口供阅读 UI 展示，编号不变
            self.assertEqual(status["chapter_count"], 6)
            self.assertIn("终局揭晓", store.chapter(status["id"], 2)["paragraphs"][3]["text"])
            # 但 blocks 只包含正文 ch1(idx=3) 与 ch2(idx=5)，完全不含目录或书前前言
            self.assertFalse(store.has_read_blocks(status["id"], Position(3, 0)))
            self.assertTrue(store.has_read_blocks(status["id"], Position(3, 5)))
            blocks = store.complete_blocks(status["id"], Position(5, 999), include_vectors=False)
            self.assertEqual([b.chapter for b in blocks], [3, 5])
            recent = store.recent_blocks_by_chars(status["id"], Position(3, 15), 2000)
            self.assertEqual([b.chapter for b in recent], [3])

    def test_unlisted_pre_toc_front_matter_and_volume_divider_before_prologue(self) -> None:
        buf: BytesIO = BytesIO()
        with ZipFile(buf, "w") as zf:
            zf.writestr("META-INF/container.xml", '<container><rootfile full-path="book.opf"/></container>')
            zf.writestr("book.opf", """
                <package>
                  <metadata><title>多卷奇幻</title></metadata>
                  <manifest>
                    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
                    <item id="f0" href="bio.html" media-type="text/html"/>
                    <item id="f1" href="vol1.html" media-type="text/html"/>
                    <item id="b0" href="prologue.html" media-type="text/html"/>
                  </manifest>
                  <spine toc="ncx"><itemref idref="f0"/><itemref idref="f1"/><itemref idref="b0"/></spine>
                </package>
            """)
            zf.writestr("toc.ncx", """
                <ncx><navMap>
                  <navPoint id="v1"><navLabel><text>第一卷</text></navLabel><content src="vol1.html"/></navPoint>
                  <navPoint id="p0"><navLabel><text>序幕</text></navLabel><content src="prologue.html"/></navPoint>
                </navMap></ncx>
            """)
            zf.writestr("bio.html", "<html><body><p>本书作者生于北方，曾获多项幻想文学大奖，这部巨著历时多年完成。</p></body></html>")
            zf.writestr("vol1.html", "<html><body><h1>第一卷</h1></body></html>")
            zf.writestr("prologue.html", "<html><body><h1>序幕</h1><p>长夜将至，森林里的风声渐渐停了。</p></body></html>")

        book = parse_epub(buf.getvalue())
        self.assertEqual([c.indexable for c in book.chapters], [False, False, True])
        self.assertEqual(book.chapters[2].title, "序幕")

    def test_all_front_matter_fallback_still_produces_blocks(self) -> None:
        buf: BytesIO = BytesIO()
        with ZipFile(buf, "w") as zf:
            zf.writestr("META-INF/container.xml", '<container><rootfile full-path="book.opf"/></container>')
            zf.writestr("book.opf", """
                <package>
                  <metadata><title>短小测试</title></metadata>
                  <manifest><item id="c0" href="c0.html" media-type="text/html"/></manifest>
                  <spine><itemref idref="c0"/></spine>
                </package>
            """)
            zf.writestr("c0.html", "<html><body><h1>前言</h1><p>这是一篇只有前言的小文件。</p></body></html>")

        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            status = store.import_book(buf.getvalue())
            self.assertGreater(status["total"], 0)


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root: Path = Path(self.enterContext(TemporaryDirectory()))
        self.store: Store = Store(self.root)

    def test_legacy_store_rebuilds_from_source_without_resetting_reading(self) -> None:
        raw = sample_book(with_cover=True)
        book = self.store.import_book(raw)
        bid = book["id"]
        self.store.mark(bid, Position(1, 3))
        self.store.claim_job()
        self.store.save_batch(bid, 0, [b"old"] * book["total"])
        with self.store.connect() as db:
            db.execute("ALTER TABLE books DROP COLUMN index_version")
            db.execute("ALTER TABLE books DROP COLUMN progress_revision")
            db.execute("UPDATE blocks SET start=1 WHERE number=0")

        migrated = Store(self.root)
        self.assertEqual(migrated.book(bid)["index_state"], "outdated")
        self.assertIsNone(migrated.claim_job())
        self.assertEqual(migrated.retry(bid)["index_state"], "outdated")
        self.assertEqual(migrated.mark(bid, Position(1, 4))["progress_revision"], 1)
        updated = migrated.import_book(raw)
        self.assertEqual(updated["index_version"], book["index_version"])
        self.assertEqual((updated["progress_chapter"], updated["progress_offset"]), (1, 4))
        self.assertEqual((updated["index_state"], updated["indexed"]), ("queued", 0))
        self.assertEqual(migrated.cover(bid)[0], PNG_1X1)
        with migrated.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(vector) FROM blocks").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT start FROM blocks WHERE number=0").fetchone()[0], 0)
        self.assertEqual(migrated.claim_job(), bid)
        migrated.save_batch(bid, 0, [b"new"])
        self.assertEqual(migrated.import_book(raw)["indexed"], 1)
        self.assertEqual(Store(self.root).book(bid)["index_state"], "queued")

    def test_rebuild_rolls_back_if_original_coordinates_no_longer_match(self) -> None:
        raw = sample_book()
        book = self.store.import_book(raw)
        with self.store.connect() as db:
            db.execute("UPDATE books SET index_version=1, index_state='outdated'")
            db.execute("UPDATE chapters SET text='changed' WHERE number=0")
            db.execute("UPDATE blocks SET vector=x'00'")
        with self.assertRaises(BookFormatError):
            self.store.import_book(raw)
        self.assertEqual(self.store.book(book["id"])["index_state"], "outdated")
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(vector) FROM blocks").fetchone()[0], book["total"])

    def test_import_deduplicates_and_preserves_progress(self) -> None:
        raw: bytes = sample_book(with_cover=True)
        first: BookStatus = self.store.import_book(raw)
        self.store.mark(first["id"], Position(1, 3))
        second: BookStatus = self.store.import_book(raw)
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(second["progress_chapter"], 1)
        self.assertEqual(second["progress_offset"], 3)
        cover_bytes, cover_mime = self.store.cover(first["id"])
        self.assertEqual(cover_bytes, PNG_1X1)
        self.assertEqual(cover_mime, "image/png")

    def test_contents_chapter_and_unknown_book_errors(self) -> None:
        status: BookStatus = self.store.import_book(sample_book())
        contents: BookContents = self.store.contents(status["id"])
        self.assertEqual(len(contents["chapters"]), 12)
        ch0: ChapterBody = self.store.chapter(status["id"], 0)
        self.assertEqual(ch0["title"], "第 1 章")
        self.assertGreaterEqual(len(ch0["paragraphs"]), 1)
        with self.assertRaises(UnknownBook):
            self.store.book("0" * 32)
        with self.assertRaises(UnknownBook):
            self.store.chapter(status["id"], 99)
        with self.assertRaises(UnknownBook):
            self.store.cover(status["id"])

    def test_mark_validation_and_hold_read_position_lock(self) -> None:
        book_id: str = self.store.import_book(sample_book())["id"]
        with self.assertRaises(ValueError):
            self.store.mark(book_id, Position(0, 99999))
        with self.store.hold_read_position(book_id):
            with self.assertRaises(ProgressLocked):
                self.store.mark(book_id, Position(0, 1))
        updated: BookStatus = self.store.mark(book_id, Position(0, 2))
        self.assertEqual(updated["progress_offset"], 2)

    def test_concurrent_mark_serialized(self) -> None:
        book_id: str = self.store.import_book(sample_book())["id"]
        barrier: Barrier = Barrier(2)
        results: list[int] = []

        def worker(ch: int) -> None:
            barrier.wait()
            res = self.store.mark(book_id, Position(ch, 1))
            results.append(res["progress_chapter"])

        t1 = Thread(target=worker, args=(1,))
        t2 = Thread(target=worker, args=(2,))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self.assertEqual(sorted(results), [1, 2])

    def test_index_lifecycle_and_building_reset_on_restart(self) -> None:
        book_id: str = self.store.import_book(sample_book())["id"]
        self.assertEqual(self.store.claim_job(), book_id)
        self.assertEqual(self.store.book(book_id)["index_state"], "building")
        # 模拟重启 Store：中断的 building 应回退为 queued
        restarted: Store = Store(self.root)
        self.assertEqual(restarted.book(book_id)["index_state"], "queued")
        self.assertEqual(restarted.claim_job(), book_id)
        restarted.fail_job(book_id, "模型缺失")
        self.assertEqual(restarted.book(book_id)["index_state"], "failed")
        retried: BookStatus = restarted.retry(book_id)
        self.assertEqual(retried["index_state"], "queued")
        self.assertIsNone(retried["index_error"])

    def test_restart_resumes_at_first_uncommitted_block_and_rejects_stale_batches(self) -> None:
        book = self.store.import_book(sample_book())
        book_id = book["id"]
        self.assertEqual(self.store.claim_job(), book_id)
        vectors = [i.to_bytes(4, "little") for i in range(book["total"])]
        self.assertFalse(self.store.save_batch(book_id, 0, vectors[:3]))
        self.store.mark(book_id, Position(2, 1))

        restarted = Store(self.root)
        self.assertEqual(restarted.claim_job(), book_id)
        self.assertEqual([row["number"] for row in restarted.index_batch(book_id, 2)], [3, 4])
        for start in (0, 4):
            with self.subTest(start=start), self.assertRaises(RuntimeError):
                restarted.save_batch(book_id, start, [b"late"])
        self.assertEqual(restarted.book(book_id)["indexed"], 3)
        self.assertTrue(restarted.save_batch(book_id, 3, vectors[3:]))
        saved = restarted.book(book_id)
        self.assertEqual(saved["index_state"], "ready")
        self.assertEqual((saved["progress_chapter"], saved["progress_offset"]), (2, 1))
        blocks = restarted.complete_blocks(book_id, Position(book["chapter_count"], 0))
        self.assertEqual([block.vector for block in blocks], vectors)

    def test_complete_and_recent_blocks_enforce_reading_boundary(self) -> None:
        book: BookStatus = self.store.import_book(sample_book())
        book_id: str = book["id"]
        self.store.claim_job()
        self.store.save_batch(book_id, 0, [b"\x00\x00\x80\x3f"] * book["total"])
        ch10: ChapterBody = self.store.chapter(book_id, 10)
        p: Paragraph = ch10["paragraphs"][-1]
        offset: int = p["start"] + p["text"].index("未读密信")
        boundary: Position = Position(10, offset)

        complete: list[Block] = self.store.complete_blocks(book_id, boundary, include_vectors=False)
        self.assertEqual([b.chapter for b in complete], list(range(10)))
        self.assertTrue(self.store.has_read_blocks(book_id, boundary))
        self.assertFalse(self.store.has_read_blocks(book_id, Position(0, 0)))

        partial: Block | None = self.store.partial_block(book_id, boundary)
        self.assertIsNotNone(partial)
        assert partial is not None
        self.assertEqual(partial.chapter, 10)
        self.assertEqual(partial.end, offset)
        self.assertIsNone(partial.vector)
        self.assertNotIn("未读密信", partial.text)
        # 边界正好落在整块结尾时不产生额外半块
        self.assertIsNone(self.store.partial_block(book_id, Position(10, 0)))

        recent: list[Block] = self.store.recent_blocks(book_id, boundary, 2)
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[-1].chapter, 10)
        self.assertEqual(recent[-1].end, offset)
        self.assertNotIn("未读密信", recent[-1].text)

        by_chars: list[Block] = self.store.recent_blocks_by_chars(book_id, boundary, 30)
        self.assertGreaterEqual(sum(len(b.text) for b in by_chars), 30)
        self.assertEqual(by_chars[-1].chapter, 10)
        self.assertEqual(by_chars[-1].end, offset)
        self.assertNotIn("未读密信", by_chars[-1].text)
        self.assertEqual([b.id for b in by_chars], sorted(b.id for b in by_chars))
        self.assertEqual(self.store.recent_blocks_by_chars(book_id, boundary, 0), [])
