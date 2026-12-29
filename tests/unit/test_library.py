from io import BytesIO
import unittest
from zipfile import ZipFile

from backend.engine.parsers import BookFormatError, parse_epub, split_chapter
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

        self.assertIn("终局揭晓", book.chapters[2].paragraphs[3])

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

    def test_front_matter_only_epub_preserves_text(self) -> None:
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

        parsed = parse_epub(buf.getvalue())
        self.assertTrue(parsed.chapters[0].paragraphs)
