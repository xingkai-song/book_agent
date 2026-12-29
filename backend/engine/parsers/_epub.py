# [Layer 1 · 书库模块 · 内部实现] EPUB 解析入口。按书包描述文件找到正文，再结合目录锚点，把多个 XHTML 文件转成纯文本章节。
# 索引任务根据解析结果计算正文坐标和检索块范围。
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from io import BytesIO
import posixpath
from urllib.parse import SplitResult, unquote, urlsplit
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

class BookFormatError(ValueError):
    """EPUB 结构损坏、缺失正文或受加密保护。"""


@dataclass(frozen=True)
class Chapter:
    """EPUB 解析出的单个章节纯文本结果，供索引任务写入章节表并切分检索块。"""

    title: str  # 章节标题
    group: str  # 上层目录分组名（无分组时为空字符串）
    reference: str  # 压缩包内路径及锚点（如 text/part1.xhtml#s1）
    paragraphs: list[str]  # 该章包含的纯文本段落列表
    indexable: bool = True  # 是否切分检索块并建库（目录页与书前非正文设为 False，防止剧透与噪音）


@dataclass(frozen=True)
class Book:
    """parse_epub() 解析整本 EPUB 后产出的内存书籍对象。"""

    title: str  # 书名
    author: str  # 作者
    chapters: list[Chapter]  # 按主阅读顺序解析出的章节列表
    cover: bytes | None  # 封面图片原始字节（无可用封面或超 8MB 时为 None）
    cover_type: str | None  # 封面图片的 MIME 类型（如 image/png；无封面时为 None）


@dataclass(frozen=True)
class Section:
    """EPUB 目录（NCX 或 XHTML nav）中的一条导航记录，用于把同一 XHTML 按锚点拆章。"""

    path: str  # 指向压缩包内正文文件的规范化路径
    anchor: str  # 文件内的锚点 ID（无片段标识时为空字符串）
    label: str  # 目录显示的章节标题
    group: str  # 上层目录分组标题


class BodyText(HTMLParser):
    """基于 HTMLParser 事件流的正文提取器：按块级标签切分段落、记录锚点并跳过样式/注音等非正文。"""
    # 用 HTMLParser 事件流提取可读正文。块级标签切段，导航、样式和注音等内容跳过。
    BREAKS: set[str] = set("address article aside blockquote dd div dl dt figcaption figure footer h1 h2 h3 h4 h5 h6 header hr li main ol p pre section td tr ul br".split())
    SKIP: set[str] = {"head", "script", "style", "nav", "svg", "math", "rt", "rp"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[str] = []  # 已提取出的纯文本段落列表
        self.link_paragraphs: list[bool] = []  # 与 paragraphs 对齐：该段是否主要由站内跳转链接构成（用于识别正文目录页）
        self.anchors: dict[str, int] = {}  # HTML 元素锚点(id/name) -> 对应的段落起始索引
        self.heading: str = ""  # 文件内首个标题标签(h1-h6)文本，用作无目录项首节的兜底标题
        self._pieces: list[str] = []  # 当前正在累积的段落行内文本碎片
        self._skipped: list[str] = []  # 处于跳过标签(如 script/style/rt)内的标签嵌套栈
        self._in_heading: bool = False  # 当前是否正位于 h1-h6 标题标签内部
        self._internal_link_depth: int = 0  # 当前处于站内 <a href> 链接标签内的嵌套深度
        self._link_chars: int = 0  # 当前段落在站内链接内的非空白字符数
        self._plain_chars: int = 0  # 当前段落在站内链接外的非空白字符数

    def _flush(self) -> None:
        # 合并行内标记拆开的文本片段，再压缩空白。段落与首个有效标题共用这份文本。
        text: str = " ".join("".join(self._pieces).split())
        self._pieces.clear()
        total_chars: int = self._link_chars + self._plain_chars
        mostly_link: bool = self._link_chars > 0 and self._link_chars >= 0.7 * total_chars
        self._link_chars = 0
        self._plain_chars = 0
        if text:
            self.paragraphs.append(text)
            self.link_paragraphs.append(mostly_link)
            if self._in_heading and not self.heading:
                self.heading = text

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self._skipped.append(tag)
        if self._skipped:
            return
        attributes: dict[str, str | None] = dict(attrs)
        anchor: str | None = attributes.get("id") or (attributes.get("name") if tag == "a" else None)
        if tag in self.BREAKS or anchor:
            self._flush()
        if anchor:
            # 锚点记为下一段的索引，后面可按这个索引拆开同一个 XHTML 文档里的多个章节。
            self.anchors.setdefault(anchor, len(self.paragraphs))
        if tag == "a":
            href: str = (attributes.get("href") or "").strip()
            if href:
                parsed: SplitResult = urlsplit(href)
                if not parsed.scheme and not parsed.netloc:
                    self._internal_link_depth += 1
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._in_heading = True

    def handle_endtag(self, tag: str) -> None:
        if self._skipped:
            if tag == self._skipped[-1]:
                self._skipped.pop()
            return
        if tag in self.BREAKS:
            self._flush()
        if tag == "a" and self._internal_link_depth > 0:
            self._internal_link_depth -= 1
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._in_heading = False

    def handle_data(self, data: str) -> None:
        if not self._skipped:
            self._pieces.append(data)
            non_ws: int = sum(1 for ch in data if not ch.isspace())
            if self._internal_link_depth > 0:
                self._link_chars += non_ws
            else:
                self._plain_chars += non_ws

    def close(self) -> None:
        super().close()
        self._flush()


def _reference(base: str, href: str) -> tuple[str, str]:
    # EPUB 内部路径用正斜杠。相对路径从引用文件所在目录解析，片段标识单独用作锚点。
    uri: SplitResult = urlsplit(href)
    if uri.scheme or uri.netloc:
        return "", ""
    relative: str = unquote(uri.path)
    path: str = posixpath.normpath(posixpath.join(posixpath.dirname(base), relative)) if relative else base
    return path, unquote(uri.fragment)


def _ncx_sections(archive: ZipFile, toc_path: str) -> list[Section]:
    # EPUB 2 的目录来自 NCX navPoint。递归遍历并记录上层分组。
    root: ET.Element = ET.fromstring(archive.read(toc_path))
    parent: ET.Element | None = root.find("./{*}navMap")
    result: list[Section] = []

    def visit(node: ET.Element, group: str = "") -> None:
        for entry in node.findall("./{*}navPoint"):
            label: str = (entry.findtext("./{*}navLabel/{*}text") or "").strip()
            source: ET.Element | None = entry.find("./{*}content")
            if source is not None:
                anchor: str
                path: str
                path, anchor = _reference(toc_path, source.get("src", ""))
                if path and label:
                    result.append(Section(path, anchor, label, group))
            visit(entry, group or label)

    if parent is not None:
        visit(parent)
    return result


def _nav_sections(archive: ZipFile, toc_path: str) -> list[Section]:
    # EPUB 3 的目录多为 XHTML nav，优先选择 epub:type 带 toc 的节点。
    # 目录项可以只有分组文本，子项仍会继续遍历。
    root: ET.Element = ET.fromstring(archive.read(toc_path))
    parents: list[ET.Element] = root.findall(".//{*}nav")
    parent: ET.Element | None = next(
        (node for node in parents if "toc" in node.get("{http://www.idpf.org/2007/ops}type", "").split()),
        parents[0] if parents else None,
    )
    result: list[Section] = []

    def visit(node: ET.Element, group: str = "") -> None:
        for entry in node.findall("./{*}ol/{*}li"):
            label_node: ET.Element | None = entry.find("./{*}a")
            if label_node is None:
                label_node = entry.find("./{*}span")
            label: str = " ".join("".join(label_node.itertext()).split()) if label_node is not None else ""
            href: str | None = label_node.get("href") if label_node is not None else None
            if href and label:
                anchor: str
                path: str
                path, anchor = _reference(toc_path, href)
                if path:
                    result.append(Section(path, anchor, label, group))
            visit(entry, group or label)

    if parent is not None:
        visit(parent)
    return result


EPUB_TYPE_ATTR: str = "{http://www.idpf.org/2007/ops}type"
GUIDE_FRONT_TYPES: set[str] = {
    "cover", "title-page", "toc", "copyright-page", "dedication",
    "foreword", "preface", "acknowledgements", "acknowledgments",
    "epigraph", "colophon", "loi", "lot",
}
LANDMARK_FRONT_TYPES: set[str] = {
    "frontmatter", "cover", "titlepage", "copyright-page", "toc",
    "foreword", "preface", "dedication",
}
TOC_HEADINGS: set[str] = {
    "目录", "总目录", "總目錄", "目録", "目次", "contents", "tableofcontents", "toc",
}
FRONT_MATTER_HEADINGS: tuple[str, ...] = (
    "书名页", "扉页", "封面", "版权页", "版权信息", "版权声明",
    "出版说明", "出版前言", "内容简介", "内容提要", "作者简介", "作者介绍",
    "译者简介", "译者序", "前言", "导言", "导读", "序言", "自序", "代序",
    "致谢", "献词", "题献", "目录", "总目录", "目次",
    "contents", "tableofcontents", "copyright", "titlepage", "cover",
    "preface", "foreword", "acknowledgments", "acknowledgements",
    "dedication", "abouttheauthor",
)
STRIP_CHARS: str = "《》【】[]()（）:：·-—_　 \t\r\n"


def _normalize_heading(text: str) -> str:
    return "".join(ch for ch in text if ch not in STRIP_CHARS).casefold()


def _landmarks(archive: ZipFile, nav_path: str) -> tuple[set[str], set[str], tuple[str, str] | None]:
    toc_paths: set[str] = set()
    front_paths: set[str] = set()
    body_ref: tuple[str, str] | None = None
    root: ET.Element = ET.fromstring(archive.read(nav_path))
    for nav in root.findall(".//{*}nav"):
        if "landmarks" not in nav.get(EPUB_TYPE_ATTR, "").split():
            continue
        for link in nav.findall(".//{*}a"):
            href: str = link.get("href", "")
            if not href:
                continue
            path, anchor = _reference(nav_path, href)
            if not path:
                continue
            types: set[str] = set(link.get(EPUB_TYPE_ATTR, "").casefold().split())
            if "toc" in types:
                toc_paths.add(path)
            if types & LANDMARK_FRONT_TYPES:
                front_paths.add(path)
            if "bodymatter" in types and body_ref is None:
                body_ref = (path, anchor)
    return toc_paths, front_paths, body_ref


def _is_toc_chapter(
    path: str,
    title: str,
    paragraphs: list[str],
    link_flags: list[bool],
    guide_toc_paths: set[str],
) -> bool:
    if path in guide_toc_paths:
        return True
    if _normalize_heading(title) in TOC_HEADINGS:
        return True
    if paragraphs and len(paragraphs[0]) <= 30 and _normalize_heading(paragraphs[0]) in TOC_HEADINGS:
        return True
    if len(link_flags) >= 5:
        body_links: list[bool] = link_flags[1:]
        if sum(body_links) / len(body_links) >= 0.7:
            return True
    return False


def _is_front_matter_heading(title: str, paragraphs: list[str]) -> bool:
    candidates: list[str] = [_normalize_heading(title)]
    if paragraphs and len(paragraphs[0]) <= 40:
        candidates.append(_normalize_heading(paragraphs[0]))
    return any(cand and cand.startswith(FRONT_MATTER_HEADINGS) for cand in candidates)


def _is_title_divider(paragraphs: list[str]) -> bool:
    joined: str = "".join(paragraphs).strip()
    return len(joined) <= 40 and not any(mark in joined for mark in "。！？.!?")


def _mark_indexable(
    raw_chapters: list[tuple[Section, str, str, list[str], list[bool]]],
    directory: dict[str, list[Section]],
    guide_toc_paths: set[str],
    guide_front_paths: set[str],
    guide_text_ref: tuple[str, str] | None,
) -> list[Chapter]:
    if not raw_chapters:
        return []
    is_toc: list[bool] = [
        _is_toc_chapter(path, sec.label, paras, links, guide_toc_paths)
        for sec, _addr, path, paras, links in raw_chapters
    ]
    guide_text_idx: int | None = None
    if guide_text_ref is not None:
        g_path, g_anchor = guide_text_ref
        for idx, (sec, _addr, path, _paras, _links) in enumerate(raw_chapters):
            if path == g_path and (not g_anchor or sec.anchor == g_anchor):
                guide_text_idx = idx
                break
        if guide_text_idx is None:
            for idx, (_sec, _addr, path, _paras, _links) in enumerate(raw_chapters):
                if path == g_path:
                    guide_text_idx = idx
                    break

    first_toc_idx: int = next(
        (idx for idx, (_sec, _addr, path, _paras, _links) in enumerate(raw_chapters) if path in directory),
        0,
    ) if directory else 0

    body_start: int = guide_text_idx if guide_text_idx is not None else 0
    while body_start < len(raw_chapters):
        sec, _addr, path, paras, _links = raw_chapters[body_start]
        explicit_text_target: bool = guide_text_idx is not None and body_start == guide_text_idx
        unlisted_pre_toc: bool = bool(directory) and body_start < first_toc_idx and path not in directory
        in_front_guide: bool = path in guide_front_paths and not explicit_text_target
        if (
            is_toc[body_start]
            or in_front_guide
            or _is_front_matter_heading(sec.label, paras)
            or unlisted_pre_toc
            or _is_title_divider(paras)
        ):
            body_start += 1
        else:
            break

    flags: list[bool] = [
        (idx >= body_start) and (not is_toc[idx])
        for idx in range(len(raw_chapters))
    ]
    if not any(flags):
        flags = [True] * len(raw_chapters)
    return [
        Chapter(sec.label, sec.group, addr, paras, indexable=ok)
        for (sec, addr, _path, paras, _links), ok in zip(raw_chapters, flags)
    ]


def _read_cover(
    archive: ZipFile, package_path: str, package: ET.Element, manifest: dict[str, ET.Element],
) -> tuple[bytes | None, str | None]:
    # 优先用 manifest 里标记为 cover-image 的文件，否则按旧版 metadata 的 cover ID 查找。
    # 可接受的图片类型和大小有限，缺少可用封面时，前端会用书名作为封面。
    cover_id: str | None = next(
        (node.get("content") for node in package.findall("./{*}metadata/{*}meta") if node.get("name") == "cover"),
        None,
    )
    cover: ET.Element | None = next(
        (item for item in manifest.values() if "cover-image" in item.get("properties", "").split()),
        manifest.get(cover_id) if cover_id is not None else None,
    )
    if cover is not None and cover.get("media-type") in {"image/jpeg", "image/png", "image/webp", "image/gif"}:
        path: str
        path, _ = _reference(package_path, cover.get("href", ""))
        if path in archive.namelist() and archive.getinfo(path).file_size <= 8 * 1024 * 1024:
            return archive.read(path), cover.get("media-type")
    return None, None


def _read_book(archive: ZipFile) -> Book:
    # container.xml 指向书包描述文件。manifest 用 ID 找文件，spine 给出正文的阅读顺序。
    if len(archive.infolist()) > 15000:
        raise BookFormatError("EPUB 内文件过多。")
    if sum(item.file_size for item in archive.infolist()) > 384 * 1024 * 1024:
        raise BookFormatError("这本 EPUB 解压后过大。")
    package_root: ET.Element | None = ET.fromstring(archive.read("META-INF/container.xml")).find(".//{*}rootfile")
    if package_root is None:
        raise BookFormatError("EPUB 缺少书籍描述文件。")
    package_path: str = package_root.attrib["full-path"]
    package: ET.Element = ET.fromstring(archive.read(package_path))
    manifest: dict[str, ET.Element] = {entry.attrib["id"]: entry for entry in package.findall("./{*}manifest/{*}item")}
    spine: ET.Element | None = package.find("./{*}spine")
    if spine is None:
        raise BookFormatError("EPUB 缺少正文阅读顺序。")

    nav: ET.Element | None = next((item for item in manifest.values() if "nav" in item.get("properties", "").split()), None)
    toc_id: str | None = spine.get("toc")
    ncx: ET.Element | None = manifest.get(toc_id) if toc_id is not None else None
    nav_path: str = _reference(package_path, nav.attrib["href"])[0] if nav is not None else ""
    sections: list[Section] = []
    guide_toc_paths: set[str] = set()
    guide_front_paths: set[str] = set()
    guide_text_ref: tuple[str, str] | None = None

    for ref in package.findall("./{*}guide/{*}reference"):
        ref_type: str = (ref.get("type") or "").strip().casefold()
        ref_path: str
        ref_anchor: str
        ref_path, ref_anchor = _reference(package_path, ref.get("href", ""))
        if not ref_path:
            continue
        if ref_type == "toc":
            guide_toc_paths.add(ref_path)
        if ref_type in GUIDE_FRONT_TYPES:
            guide_front_paths.add(ref_path)
        if ref_type == "text" and guide_text_ref is None:
            guide_text_ref = (ref_path, ref_anchor)

    try:
        if nav is not None:
            sections = _nav_sections(archive, nav_path)
            l_toc, l_front, l_body = _landmarks(archive, nav_path)
            guide_toc_paths |= l_toc
            guide_front_paths |= l_front
            if l_body is not None:
                guide_text_ref = l_body
        elif ncx is not None:
            sections = _ncx_sections(archive, _reference(package_path, ncx.attrib["href"])[0])
    except (ET.ParseError, KeyError, ValueError):
        # 目录损坏时仍能沿 spine 读正文，章节标题可由正文标题兜底。
        sections = []
    directory: dict[str, list[Section]] = {}
    for section in sections:
        directory.setdefault(section.path, []).append(section)

    raw_chapters: list[tuple[Section, str, str, list[str], list[bool]]] = []
    # 按 spine 走主阅读顺序。被标记为非线性且目录未引用的附属内容会跳过。
    for reference in spine.findall("./{*}itemref"):
        item_id: str | None = reference.get("idref")
        if item_id is None:
            continue
        item: ET.Element | None = manifest.get(item_id)
        if item is None or item is nav or item.get("media-type") not in {"application/xhtml+xml", "text/html"}:
            continue
        path: str
        path, _ = _reference(package_path, item.attrib["href"])
        if reference.get("linear") == "no" and path not in directory:
            continue
        parser: BodyText = BodyText()
        raw: bytes = archive.read(path)
        try:
            text: str = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = raw.decode("utf-16")
            except UnicodeError as error:
                raise BookFormatError("正文不是可读取的 Unicode 文本，可能受 DRM 保护。") from error
        parser.feed(text)
        parser.close()
        if not parser.paragraphs:
            continue

        breaks: dict[int, Section] = {}
        # 把目录里的锚点映射到已提取的段落。一个正文文件可以被多个有效锚点拆成多章。
        for section in directory.get(path, []):
            start: int | None = parser.anchors.get(section.anchor) if section.anchor else 0
            if start is not None and start < len(parser.paragraphs):
                # 分组和实际章节可能指到同一段，后遍历到的目录项覆盖前一项。
                breaks[start] = section
        if 0 not in breaks:
            # 文件开头即使没有目录项，也用正文首个标题或节号生成一节，保留前面的正文。
            group: str = next((item.group for item in breaks.values() if item.group), "")
            label: str = parser.heading or f"第 {len(raw_chapters) + 1} 节"
            breaks[0] = Section(path, "", label, group)
        offsets: list[int] = sorted(breaks)
        for start, end in zip(offsets, offsets[1:] + [len(parser.paragraphs)]):
            section: Section = breaks[start]
            address: str = path + ("#" + section.anchor if section.anchor else "")
            raw_chapters.append(
                (section, address, path, parser.paragraphs[start:end], parser.link_paragraphs[start:end])
            )

    chapters: list[Chapter] = _mark_indexable(
        raw_chapters, directory, guide_toc_paths, guide_front_paths, guide_text_ref,
    )

    if not chapters:
        raise BookFormatError("未找到可读取的正文。请使用包含文字的无 DRM EPUB。")
    title: str = (package.findtext("./{*}metadata/{*}title") or "未命名书籍").strip()
    author: str = (package.findtext("./{*}metadata/{*}creator") or "").strip()
    cover_type: str | None
    cover: bytes | None
    cover, cover_type = _read_cover(archive, package_path, package, manifest)
    return Book(title or "未命名书籍", author, chapters, cover, cover_type)


def parse_epub(data: bytes) -> Book:
    # 直接从上传字节读取压缩包，解析异常统一转换成 HTTP 层可提示给读者的书籍格式错误。
    try:
        with ZipFile(BytesIO(data)) as archive:
            return _read_book(archive)
    except BookFormatError:
        raise
    except (BadZipFile, ET.ParseError, KeyError, RuntimeError, UnicodeError, OSError, ZlibError) as error:
        raise BookFormatError("无法读取该 EPUB。请检查文件完整性和 DRM 状态。") from error


def split_chapter(text: str) -> Iterator[tuple[int, int]]:
    """Yield adjacent chapter-local character ranges, preferring sentence boundaries."""
    # 每块目标长度约 400 字，优先选附近的句末或换行处。剩余不超过 440 字时一次收尾。
    # next start 等于上一个 end，块之间连续且无重叠，边界使用章内 [start, end)。
    ends: str = "。！？；!?\n"
    start: int = 0
    while start < len(text):
        target: int = start + 400
        if len(text) <= target + 40:
            yield start, len(text)
            return
        candidates: list[int] = [pos + 1 for pos in range(target - 48, target + 39) if text[pos] in ends]
        end: int = min(candidates, key=lambda pos: abs(pos - target), default=target)
        yield start, end
        start = end
