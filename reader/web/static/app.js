// [Layer 4 · Web 接入层 · 浏览器前端] 原生浏览器前端。index.html 提供页面结构，下面的事件处理函数请求 API，再更新对应的 DOM。
// 书架、正文和问答共用当前页面，不需要重新加载文档。事件绑定和首次加载在文件末尾。
/** @typedef {"queued" | "building" | "failed" | "ready" | "outdated"} IndexState */
/**
 * 书架与状态接口返回的书籍摘要对象。
 * @typedef {object} BookStatus
 * @property {string} id 书籍 ID（EPUB 字节 SHA-256 前 32 位）
 * @property {string} title 书名
 * @property {string} author 作者
 * @property {number} chapter_count 总章节数
 * @property {number} has_cover 是否有封面（0 或 1 的整数）
 * @property {number} progress_chapter 已读位置所在章节（0-based）
 * @property {number} progress_offset 已读位置在章内的字符偏移（0-based Unicode 边界）
 * @property {number} progress_revision 已读位置的写入序号
 * @property {number} index_version 索引版本
 * @property {number} total 全书检索块总数
 * @property {number} indexed 已完成向量化的检索块数
 * @property {IndexState} index_state 当前索引状态
 * @property {string | null} index_error 索引失败时的错误详情，其余状态为 null
 */
/**
 * 目录中的单章元信息。
 * @typedef {{number: number, title: string, group_title: string, length: number}} ChapterEntry number 为 0-based 章号；length 为章节字符数
 */
/**
 * 打开书籍时返回的书籍状态与完整目录。
 * @typedef {BookStatus & {chapters: ChapterEntry[]}} BookContents
 */
/**
 * 章节内的单段正文及其字符坐标区间 [start, end)。
 * @typedef {{start: number, end: number, text: string}} Paragraph
 */
/**
 * 单章阅读接口返回的章节详情与段落列表。
 * @typedef {ChapterEntry & {paragraphs: Paragraph[]}} ChapterBody
 */
/**
 * 字符级阅读坐标（0-based 章号与 Unicode 字符边界）。
 * @typedef {{chapter: number, offset: number}} ReadingPosition
 */
/**
 * 用于比较是否超出「已读范围」的片段终点坐标。
 * @typedef {{chapter: number, end: number}} PassageEnd
 */
/**
 * 正文切片高亮范围 [start, end)。
 * @typedef {PassageEnd & {start: number}} PassageLocation
 */
/**
 * 检索详情中的候选块条目（block 为 1-based 全书检索块号，rank/score 为对应路线的名次与分数）。
 * @typedef {PassageLocation & {block: number, rank?: number, score?: number}} TracePassage
 */
/**
 * 问答证据条目：对应答案里的 [number]，sources 标明来自最近原文或检索。
 * @typedef {TracePassage & {number: number, text: string, sources: Array<"recent" | "retrieved">}} Evidence
 */
/** @typedef {"keywords" | "bm25" | "vector" | "reranked"} SearchRoute 检索路线标识 */
/**
 * 单次工具调用产出的各路候选排名或最近原文读取量。
 * @typedef {Partial<Record<SearchRoute, TracePassage[]>> & {read_count?: number, read_chars?: number, max_chars?: number}} ToolDetails
 */
/**
 * 单次工具调用的审计记录。
 * @typedef {{tool: string, arguments: Record<string, unknown>, evidence: number[], details: ToolDetails, error?: string}} ToolRecord
 */
/**
 * 单类工具预算的消耗与上限。
 * @typedef {{used: number, limit: number}} BudgetUsage
 */
/**
 * 一次问答的完整检索详情轨迹。
 * @typedef {object} RetrievalTrace
 * @property {ToolRecord[]} calls 历次工具调用记录
 * @property {number} model_requests 实际发往模型服务的请求轮数
 * @property {number} call_count 工具调用总项数
 * @property {Record<string, BudgetUsage>} budgets 各预算桶的使用情况（如 recent、search）
 */
/**
 * 多轮追问中传递的单轮历史记录。
 * @typedef {{question: string, answer: string, boundary: ReadingPosition}} ConversationTurn
 */
/**
 * POST /api/books/{id}/ask 成功响应体。
 * @typedef {{answer: string, evidence: Evidence[], retrieval: RetrievalTrace, missing_evidence: boolean, boundary: ReadingPosition}} AskResponse
 */
/**
 * 正在等待回复的提问占位对象。
 * @typedef {{question: string}} PendingQuestion
 */
/**
 * 问答成功并附带原问题的单轮展示状态。
 * @typedef {AskResponse & PendingQuestion} AnswerTurn
 */
/**
 * 问答提示或错误状态（如进度回退截断、请求失败）。
 * @typedef {{note: string, error?: boolean}} AnswerNotice
 */
/**
 * 单本书当前缓存在问答面板中的多轮伴读会话。
 * @typedef {{turns: AnswerTurn[], notice: AnswerNotice | null}} BookConversation
 */
/**
 * GET /api/settings 返回的安全设置视图（不含 API Key 明文）。
 * @typedef {"openai" | "codex" | "antigravity"} Provider
 * @typedef {{provider: Provider, base_url: string, model: string, has_api_key: boolean}} ModelProfile
 * @typedef {ModelProfile & {profiles: Record<Provider, ModelProfile>}} PublicSettings
 */
/**
 * 跳转引用前的浏览位置快照，用于「返回阅读位置」原地恢复。
 * @typedef {{chapter: ChapterBody, scrollTop: number, assistantOpen: boolean}} CitationOrigin
 */
/**
 * 切章时可选的定位与引用高亮参数。
 * @typedef {{at?: number | null, citation?: PassageLocation | null}} ChapterOptions
 */
/**
 * 渲染章节时包含滚动位置恢复的完整选项。
 * @typedef {ChapterOptions & {scrollTop?: number}} RenderChapterOptions
 */
/**
 * 单页应用全局内存状态。
 * @typedef {object} ReaderState
 * @property {BookStatus[]} books 书架书籍列表
 * @property {BookContents | null} book 当前打开的书籍及目录（位于书架视图时为 null）
 * @property {ChapterBody | null} chapter 当前正在浏览的章节正文
 * @property {"shelf" | "reader"} view 当前所处视图：书架或阅读页
 * @property {number} navigation 打开书籍请求的递增序号，用于丢弃过期异步响应
 * @property {number} chapterRequest 切章请求的递增序号，用于丢弃连点时的过期响应
 * @property {boolean} directoryOpen 左侧目录面板是否展开
 * @property {boolean} assistantOpen 右侧伴读问答面板是否展开
 * @property {boolean} settingPosition 是否处于点击正文标记已读位置的模式
 * @property {boolean} savingPosition 是否正在向服务端提交已读位置
 * @property {boolean} uploading 是否正在上传 EPUB 文件
 * @property {Map<string, BookConversation>} conversations 按书籍 ID 缓存的多轮伴读会话
 * @property {PendingQuestion | null} pending 当前视图正在等待回答的问题
 * @property {Set<string | undefined>} waitingBooks 后台仍有提问请求未结束的书籍 ID 集合
 * @property {PassageLocation | null} highlight 当前在正文中高亮展示的引用区间
 * @property {CitationOrigin | null} citationOrigin 点击引用跳转前保存的阅读现场
 * @property {PublicSettings | null} settings 最近一次加载的公开模型设置
 */
/**
 * index.html 中所有固定 DOM 元素 ID 到其具体 HTML 元素类型的映射。
 * @typedef {object} PageElements
 * @property {HTMLSelectElement} ai-provider
 * @property {HTMLParagraphElement} provider-hint
 * @property {HTMLElement} api-key-row
 * @property {HTMLElement} base-url-row
 * @property {HTMLButtonElement} test-connection
 * @property {HTMLButtonElement} save-settings
 * @property {HTMLInputElement} api-key
 * @property {HTMLButtonElement} ask-close
 * @property {HTMLFormElement} ask-form
 * @property {HTMLSpanElement} ask-hint
 * @property {HTMLSpanElement} ask-keyboard-hint
 * @property {HTMLButtonElement} ask-reset
 * @property {HTMLDivElement} ask-result
 * @property {HTMLButtonElement} ask-submit
 * @property {HTMLSpanElement} ask-submit-label
 * @property {HTMLButtonElement} ask-toggle
 * @property {HTMLElement} assistant
 * @property {HTMLInputElement} base-url
 * @property {HTMLInputElement} book-file
 * @property {HTMLDivElement} book-grid
 * @property {HTMLParagraphElement} chapter-number
 * @property {HTMLDivElement} chapter-scroll
 * @property {HTMLParagraphElement} chapter-status
 * @property {HTMLDivElement} chapter-text
 * @property {HTMLHeadingElement} chapter-title
 * @property {HTMLInputElement} clear-key
 * @property {HTMLElement} clear-key-row
 * @property {HTMLSpanElement} current-title
 * @property {HTMLDivElement} drawer-scrim
 * @property {HTMLElement} empty-shelf
 * @property {HTMLButtonElement} home-button
 * @property {HTMLDivElement} index-status
 * @property {HTMLButtonElement} mark-toggle
 * @property {HTMLInputElement} model-name
 * @property {HTMLButtonElement} next-chapter
 * @property {HTMLDivElement} notice
 * @property {HTMLButtonElement} previous-chapter
 * @property {HTMLTextAreaElement} question
 * @property {HTMLSpanElement} read-position
 * @property {HTMLElement} reader
 * @property {HTMLDivElement} reader-tools
 * @property {HTMLButtonElement} return-to-reading
 * @property {HTMLButtonElement} settings-button
 * @property {HTMLButtonElement} settings-close
 * @property {HTMLDialogElement} settings-dialog
 * @property {HTMLFormElement} settings-form
 * @property {HTMLParagraphElement} settings-status
 * @property {HTMLElement} settings-title
 * @property {HTMLElement} shelf
 * @property {HTMLParagraphElement} shelf-count
 * @property {HTMLElement} toc
 * @property {HTMLButtonElement} toc-close
 * @property {HTMLElement} toc-list
 * @property {HTMLButtonElement} toc-toggle
 * @property {HTMLParagraphElement} upload-status
 */

// 这些 ID 都在 index.html 中固定声明，可按对应标签类型读取。
/**
 * @template {keyof PageElements} Id
 * @param {Id} id
 * @returns {PageElements[Id]}
 */
const $ = (id) => /** @type {PageElements[Id]} */ (document.getElementById(id));
// 与 style.css 的抽屉断点一致。窄屏的目录和问答面板覆盖在正文上。
/** @type {MediaQueryList} */
const phoneLayout = matchMedia("(max-width: 1040px)");
// book.progress_* 是服务端保存的已读位置。chapter 是正在浏览的章节，点目录或引用会改变它。
/** @type {ReaderState} */
const state = {
  books: [],
  book: null,
  chapter: null,
  view: "shelf",
  // 两类异步请求分别编号，打开书的返回与切章的返回都要核对当前页面是否仍需要它。
  navigation: 0,
  chapterRequest: 0,
  directoryOpen: true,
  assistantOpen: true,
  settingPosition: false,
  savingPosition: false,
  uploading: false,
  // 每本书缓存多轮伴读会话。pending 管当前界面，waitingBooks 还记着切走后仍在运行的请求。
  conversations: new Map(),
  pending: null,
  waitingBooks: new Set(),
  highlight: null,
  citationOrigin: null,
  settings: null,
};

/**
 * @template {keyof HTMLElementTagNameMap} Tag
 * @param {Tag} tag
 * @param {string} [className]
 * @param {string} [text]
 * @returns {HTMLElementTagNameMap[Tag]}
 */
function element(tag, className, text) {
  // 书名、正文与模型输出都用文本节点显示，浏览器会按原字面内容渲染。
  /** @type {HTMLElementTagNameMap[Tag]} */
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/**
 * @param {string} text
 * @param {string} className
 * @param {(event: MouseEvent) => void} action
 * @returns {HTMLButtonElement}
 */
function makeButton(text, className, action) {
  /** @type {HTMLButtonElement} */
  const button = element("button", className, text);
  button.type = "button";
  button.addEventListener("click", action);
  return button;
}

class ProgressChangedError extends Error {
  /** @param {string} message @param {BookStatus} book */
  constructor(message, book) {
    super(message);
    this.book = book;
  }
}

/**
 * @template T
 * @param {string} path
 * @param {RequestInit} [options]
 * @returns {Promise<T>}
 */
async function api(path, options = {}) {
  // JSON 接口统一处理 HTTP 错误。上层只需捕获 Error 并决定把提示放在哪里。
  /** @type {Response} */
  const response = await fetch(path, options);
  /** @type {T & {error?: string, code?: string, book?: BookStatus}} */
  const data = await response.json();
  if (response.status === 409 && data.code === "progress_changed" && data.book) {
    throw new ProgressChangedError(data.error || "已读位置已变化。", data.book);
  }
  if (!response.ok) throw new Error(data.error || "请求未能完成。");
  return data;
}

/**
 * @template T
 * @param {string} path
 * @param {Record<string, unknown>} data
 * @returns {Promise<T>}
 */
function post(path, data) {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

/**
 * @param {HTMLElement} node
 * @param {string} message
 * @param {boolean} [error]
 * @returns {void}
 */
function feedback(node, message, error = false) {
  node.textContent = message;
  node.hidden = !message;
  node.dataset.error = String(error);
}

/** @type {number | undefined} */
let noticeTimer;
/**
 * @param {string} message
 * @param {boolean} [error]
 * @returns {void}
 */
function notify(message, error = false) {
  feedback($("notice"), message, error);
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => feedback($("notice"), ""), 3200);
}

/**
 * @param {string} [id]
 * @returns {string}
 */
function bookPath(id = state.book?.id) {
  return `/api/books/${id}`;
}

/**
 * @param {HTMLElement} target
 * @param {BookStatus} book
 * @returns {void}
 */
function showIndex(target, book) {
  // 书架卡片和阅读页都显示同样的索引状态。重试只重新排队，进度由轮询刷新。
  target.replaceChildren();
  /** @type {string} */
  const label = {
    queued: "正在建立索引",
    building: "正在建立索引",
    failed: "索引建立失败",
    outdated: "索引需要更新",
    ready: "索引已就绪",
  }[book.index_state];
  /** @type {HTMLDivElement} */
  const caption = element("div", "progress-caption");
  caption.append(
    element("span", "", label),
    element("span", "", `${book.indexed.toLocaleString()} / ${book.total.toLocaleString()} 块`),
  );
  target.append(caption);
  if (book.index_state === "outdated") {
    target.append(element("p", "index-detail", "请在书架重新上传同一份 EPUB。阅读进度会保留。"));
    return;
  }
  if (book.index_state !== "ready") {
    /** @type {HTMLProgressElement} */
    const progress = element("progress");
    progress.max = book.total;
    progress.value = book.indexed;
    progress.setAttribute("aria-label", `${book.title}的向量索引进度`);
    target.append(progress);
  }
  if (book.index_state === "failed") {
    target.append(
      element("p", "index-detail", book.index_error || "请重试建立索引。"),
      makeButton("重试", "button secondary retry", async () => {
        try {
          /** @type {BookStatus} */
          const updated = await post(`${bookPath(book.id)}/retry`, {});
          if (state.book?.id === book.id) {
            applyStatus(updated);
          } else {
            /** @type {BookStatus | undefined} */
            const saved = state.books.find((item) => item.id === book.id);
            if (saved) Object.assign(saved, updated);
            showIndex(target, updated);
          }
        } catch (/** @type {unknown} */ error) {
          notify((/** @type {Error} */ (error)).message, true);
        }
      }),
    );
  }
}

/**
 * @returns {void}
 */
function renderShelf() {
  // 每张卡片的打开事件绑定书籍 ID。先放书名占位，有封面时把图片叠在占位上。
  $("shelf-count").textContent = state.books.length ? `已导入 ${state.books.length} 本` : "书架为空";
  $("empty-shelf").hidden = state.books.length > 0;
  /** @type {HTMLElement[]} */
  const cards = state.books.map((book) => {
    /** @type {HTMLElement} */
    const card = element("article", "book-card");
    /** @type {HTMLButtonElement} */
    const open = makeButton("", "book-open", () => openBook(book.id));
    /** @type {HTMLSpanElement} */
    const cover = element("span", "cover");
    cover.append(element("span", "cover-title", book.title));
    if (book.has_cover) {
      /** @type {HTMLImageElement} */
      const image = element("img");
      image.src = `${bookPath(book.id)}/cover`;
      image.alt = "";
      image.loading = "lazy";
      image.addEventListener("error", () => image.remove());
      cover.append(image);
    }
    open.append(cover, element("span", "book-title", book.title));
    if (book.author) open.append(element("span", "book-author", book.author));
    /** @type {HTMLDivElement} */
    const status = element("div", "book-state");
    status.dataset.bookId = book.id;
    showIndex(status, book);
    card.append(open, status);
    return card;
  });
  $("book-grid").replaceChildren(...cards);
}

/**
 * @returns {Promise<void>}
 */
async function refreshShelf() {
  /** @type {BookStatus[]} */
  const books = await api("/api/books");
  /** @type {BookStatus[]} */
  const previous = state.books;
  state.books = books;
  if (state.view !== "shelf") return;
  // 名单和顺序相同就只更新变动的进度区，避免轮询时重建整张卡片。
  if (books.map((book) => book.id).join() !== previous.map((book) => book.id).join()) {
    renderShelf();
    return;
  }
  for (const [i, book] of books.entries()) {
    if (book.index_state !== previous[i].index_state || book.indexed !== previous[i].indexed) {
      /** @type {HTMLDivElement | null} */
      const status = /** @type {HTMLDivElement | null} */ (document.querySelector(`div[data-book-id="${book.id}"]`));
      if (status) showIndex(status, book);
    }
  }
}

/**
 * @returns {void}
 */
function showShelf() {
  // 使之前的打开书请求失效，清掉阅读页临时状态，仍在进行的问答由其 finally 清理。
  ++state.navigation;
  state.view = "shelf";
  state.book = null;
  state.chapter = null;
  state.highlight = null;
  setCitationOrigin(null);
  state.pending = null;
  setMarking(false);
  $("reader").hidden = true;
  $("reader-tools").hidden = true;
  $("shelf").hidden = false;
  document.title = "书伴";
  renderShelf();
  refreshShelf().catch((error) => feedback($("upload-status"), (/** @type {Error} */ (error)).message, true));
}

/**
 * @param {File | undefined} file
 * @returns {Promise<void>}
 */
async function upload(file) {
  if (!file || state.uploading) return;
  if (!file.name.toLowerCase().endsWith(".epub")) {
    feedback($("upload-status"), "请选择 EPUB 文件。", true);
    return;
  }
  state.uploading = true;
  for (const button of /** @type {NodeListOf<HTMLButtonElement>} */ (document.querySelectorAll("[data-upload]"))) button.disabled = true;
  feedback($("upload-status"), `正在解析《${file.name.replace(/\.epub$/i, "")}》…`);
  try {
    // 上传使用原始 EPUB 字节，后端直接解包解析。加入书架后才在后台建立向量索引。
    /** @type {BookStatus} */
    const book = await api("/api/books", {
      method: "POST",
      headers: { "Content-Type": "application/epub+zip" },
      body: file,
    });
    progressChannel?.postMessage(book.id);
    await refreshShelf();
    feedback($("upload-status"), `《${book.title}》已加入书架。`);
  } catch (/** @type {unknown} */ error) {
    feedback($("upload-status"), (/** @type {Error} */ (error)).message, true);
  } finally {
    state.uploading = false;
    $("book-file").value = "";
    for (const button of /** @type {NodeListOf<HTMLButtonElement>} */ (document.querySelectorAll("[data-upload]"))) button.disabled = false;
  }
}

/**
 * @param {boolean} directoryOpen
 * @param {boolean} assistantOpen
 * @param {boolean} [instant]
 * @returns {void}
 */
function setPanels(directoryOpen, assistantOpen, instant = false) {
  state.directoryOpen = directoryOpen;
  state.assistantOpen = assistantOpen;
  $("reader").classList.toggle("instant-panels", instant);
  // 同步 CSS 显示状态、可访问性状态和导航按钮。收起的内容用 inert 移出交互范围。
  /** @type {Array<[keyof PageElements, keyof PageElements, boolean]>} */
  const panels = [
    ["toc", "toc-toggle", directoryOpen],
    ["assistant", "ask-toggle", assistantOpen],
  ];
  for (const [panelId, toggleId, open] of panels) {
    $(panelId).classList.toggle("is-open", open);
    $(panelId).inert = !open;
    $(toggleId).setAttribute("aria-expanded", String(open));
  }
  $("drawer-scrim").hidden = !phoneLayout.matches || (!directoryOpen && !assistantOpen);
}

/**
 * @param {string} id
 * @returns {Promise<void>}
 */
async function openBook(id) {
  // 先读取目录与进度，再读已读位置所在章节。第二次点击或返回书架会使旧请求失效。
  /** @type {number} */
  const navigation = ++state.navigation;
  try {
    /** @type {BookContents} */
    const book = await api(bookPath(id));
    if (navigation !== state.navigation) return;
    state.pending = null;
    state.view = "reader";
    state.book = book;
    state.chapter = null;
    state.highlight = null;
    setCitationOrigin(null);
    document.title = `${book.title} · 书伴`;
    $("current-title").textContent = book.title;
    $("shelf").hidden = true;
    $("reader").hidden = false;
    $("reader-tools").hidden = false;
    $("chapter-text").replaceChildren();
    $("chapter-title").textContent = "正在打开正文…";
    $("chapter-number").textContent = "";
    $("previous-chapter").disabled = true;
    $("next-chapter").disabled = true;
    $("question").value = "";
    setMarking(false);
    setPanels(!phoneLayout.matches, !phoneLayout.matches);
    renderToc();
    renderIndex();
    filterConversationForProgress(book);
    renderResult();
    await showChapter(book.progress_chapter, {
      at: book.progress_offset || null,
    });
  } catch (/** @type {unknown} */ error) {
    if (navigation === state.navigation) notify((/** @type {Error} */ (error)).message, true);
  }
}

/**
 * @returns {void}
 */
function renderToc() {
  // 目录按钮移动浏览位置。已读位置只在 markPosition 里提交修改。
  /** @type {HTMLElement[]} */
  const entries = [];
  /** @type {string} */
  let group = "";
  if (!state.book) return;
  for (const chapter of state.book.chapters) {
    if (chapter.group_title && chapter.group_title !== group) {
      entries.push(element("div", "toc-group", chapter.group_title));
    }
    group = chapter.group_title;
    /** @type {HTMLButtonElement} */
    const button = makeButton("", "toc-entry", () => {
      if (phoneLayout.matches) {
        setPanels(false, false);
        $("toc-toggle").focus();
      }
      showChapter(chapter.number);
    });
    button.dataset.chapter = String(chapter.number);
    button.append(element("span", "toc-order", String(chapter.number + 1).padStart(2, "0")), element("span", "", chapter.title));
    entries.push(button);
  }
  $("toc-list").replaceChildren(...entries);
}

/**
 * @returns {void}
 */
function renderPosition() {
  /** @type {BookContents | null} */
  const book = state.book;
  if (!book) return;
  $("read-position").textContent = state.settingPosition
    ? "点击正文中刚读完的字符后方"
    : book.progress_chapter || book.progress_offset
      ? `已读至第 ${book.progress_chapter + 1} 节 · 第 ${book.progress_offset} 字`
      : "尚未标记已读位置";
}

/**
 * @returns {void}
 */
function renderParagraphs() {
  // start/end 来自后端的章内字符范围。每段按已读标记和引用边界切片，再渲染为普通文字或高亮。
  /** @type {ChapterBody | null} */
  const chapter = state.chapter;
  if (!chapter || !state.book) return;
  /** @type {Pick<BookStatus, "progress_chapter" | "progress_offset">} */
  const { progress_chapter: markedChapter, progress_offset: marker } = state.book;
  /** @type {PassageLocation | null} */
  const selected = state.highlight?.chapter === chapter.number ? state.highlight : null;
  /** @type {HTMLParagraphElement[]} */
  const paragraphs = chapter.paragraphs.map((paragraph) => {
    /** @type {HTMLParagraphElement} */
    const node = element("p");
    node.dataset.start = String(paragraph.start);
    node.dataset.end = String(paragraph.end);
    node.tabIndex = -1;
    /** @type {Set<number>} */
    const points = new Set([paragraph.start, paragraph.end]);
    /** @type {boolean} */
    const drawMarker = markedChapter === chapter.number && marker >= paragraph.start && marker <= paragraph.end && marker !== 0;
    /** @type {boolean | null} */
    const highlighted = selected && selected.start < paragraph.end && selected.end > paragraph.start;
    if (drawMarker) points.add(marker);
    if (highlighted) {
      points.add(Math.max(paragraph.start, selected.start));
      points.add(Math.min(paragraph.end, selected.end));
      node.classList.add("is-selected");
    }
    /** @type {number[]} */
    const bounds = [...points].sort((a, b) => a - b);
    // Array.from 按 Unicode 码点切分，遇到扩展汉字或 emoji 也能与 Python 的字符坐标对齐。
    /** @type {string[]} */
    const chars = Array.from(paragraph.text);
    for (const [i, from] of bounds.entries()) {
      if (drawMarker && marker === from) {
        /** @type {HTMLSpanElement} */
        const line = element("span", "read-marker");
        line.setAttribute("aria-label", "已读位置");
        node.append(line);
      }
      if (i + 1 === bounds.length) break;
      /** @type {number} */
      const to = bounds[i + 1];
      /** @type {string} */
      const text = chars.slice(from - paragraph.start, to - paragraph.start).join("");
      node.append(highlighted && from >= selected.start && to <= selected.end
        ? element("mark", "cited-text", text)
        : document.createTextNode(text));
    }
    return node;
  });
  $("chapter-text").replaceChildren(...paragraphs);
}

/**
 * @param {number} offset
 * @param {boolean} [focus]
 * @returns {void}
 */
function focusAt(offset, focus = false) {
  // 找到覆盖这个偏移的段落并滚动到段首。打开引用时还会把键盘焦点交给该段落。
  /** @type {HTMLParagraphElement[]} */
  const paragraphs = /** @type {HTMLParagraphElement[]} */ ([...$("chapter-text").children]);
  /** @type {HTMLParagraphElement | undefined} */
  const target = paragraphs.find((node) => Number(node.dataset.end) > offset) ?? paragraphs.at(-1);
  if (!target) return;
  /** @type {HTMLDivElement} */
  const scroller = $("chapter-scroll");
  /** @type {number} */
  const top = target.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop - 22;
  scroller.scrollTo({ top, behavior: "instant" });
  if (focus) target.focus({ preventScroll: true });
}

/**
 * @param {ChapterBody} chapter
 * @param {RenderChapterOptions} [options]
 * @returns {void}
 */
function renderChapter(chapter, { at = null, citation = null, scrollTop = 0 } = {}) {
  if (!state.book) return;
  state.chapter = chapter;
  state.highlight = citation;
  $("chapter-title").textContent = chapter.title;
  $("chapter-number").textContent = [chapter.group_title, `第 ${chapter.number + 1} 节`].filter(Boolean).join(" · ");
  $("previous-chapter").disabled = chapter.number === 0;
  $("next-chapter").disabled = chapter.number >= state.book.chapter_count - 1;
  for (const node of $("toc-list").querySelectorAll("[aria-current]")) node.removeAttribute("aria-current");
  /** @type {Element | null} */
  const active = $("toc-list").querySelector(`[data-chapter="${chapter.number}"]`);
  active?.setAttribute("aria-current", "location");
  renderPosition();
  renderParagraphs();
  $("chapter-scroll").scrollTop = scrollTop;
  if (at !== null) focusAt(at, Boolean(citation));
}

/**
 * @param {number} number
 * @param {ChapterOptions} [options]
 * @returns {Promise<void>}
 */
async function showChapter(number, { at = null, citation = null } = {}) {
  if (!state.book || number < 0 || number >= state.book.chapter_count) return;
  /** @type {number} */
  const request = ++state.chapterRequest;
  /** @type {string} */
  const bookId = state.book.id;
  setMarking(false);
  feedback($("chapter-status"), "");
  try {
    /** @type {ChapterBody} */
    const chapter = await api(`${bookPath(bookId)}/chapters/${number}`);
    // 连点目录时，只有当前书上最后一次换章请求可以接管正文。
    if (state.book?.id !== bookId || request !== state.chapterRequest) return;
    if (citation && outside(citation, state.book)) {
      setCitationOrigin(null);
      return;
    }
    renderChapter(chapter, { at, citation });
  } catch (/** @type {unknown} */ error) {
    if (state.book?.id === bookId && request === state.chapterRequest) {
      feedback($("chapter-status"), (/** @type {Error} */ (error)).message, true);
    }
  }
}

/**
 * @param {boolean} on
 * @returns {void}
 */
function setMarking(on) {
  state.settingPosition = on;
  $("mark-toggle").setAttribute("aria-pressed", String(on));
  $("mark-toggle").textContent = on ? "取消标记" : "标记已读位置";
  $("chapter-text").classList.toggle("is-marking", on);
  renderPosition();
}

/**
 * @param {MouseEvent} event
 * @param {HTMLElement} paragraph
 * @returns {number | null}
 */
function clickedOffset(event, paragraph) {
  // DOM 提供点击落在哪个文本节点、哪个位置。段落里可能已有高亮和标记，所以用 Range
  // 从段首累计到光标，再用码点数换算成后端采用的章内字符偏移。
  /** @type {CaretPosition | null} */
  const caret = document.caretPositionFromPoint?.(event.clientX, event.clientY);
  /** @type {Range | null} */
  const rangeAtPoint = !caret ? document.caretRangeFromPoint?.(event.clientX, event.clientY) : null;
  /** @type {Node | undefined} */
  const node = caret?.offsetNode ?? rangeAtPoint?.startContainer;
  /** @type {number | undefined} */
  const offset = caret?.offset ?? rangeAtPoint?.startOffset;
  if (!node || offset === undefined || !paragraph.contains(node)) return null;
  /** @type {Range} */
  const range = document.createRange();
  range.selectNodeContents(paragraph);
  range.setEnd(node, offset);
  return Number(paragraph.dataset.start) + Array.from(range.toString()).length;
}

// 引用和检索候选都按终点判断是否完全已读，刚好结束于当前边界的片段仍可使用。
/** @type {(item: PassageEnd, book: BookStatus) => boolean} */
const outside = (item, book) => item.chapter > book.progress_chapter ||
  (item.chapter === book.progress_chapter && item.end > book.progress_offset);

/** @type {Array<[SearchRoute, string]>} */
const searchRoutes = [
  ["keywords", "完整关键词召回"],
  ["bm25", "BM25 召回"],
  ["vector", "向量召回"],
  ["reranked", "BGE 重排"],
];

/** @type {Record<string, string>} */
const toolLabels = {
  read_recent: "读取最近已读原文",
  search_keywords: "关键词检索",
  search_vectors: "向量检索",
  search_hybrid: "混合检索",
};

/**
 * @param {string} bookId
 * @returns {BookConversation}
 */
function ensureConversation(bookId) {
  /** @type {BookConversation | undefined} */
  let conversation = state.conversations.get(bookId);
  if (!conversation) {
    conversation = { turns: [], notice: null };
    state.conversations.set(bookId, conversation);
  }
  return conversation;
}

/**
 * @param {BookStatus} book
 * @returns {void}
 */
function filterConversationForProgress(book) {
  /** @type {BookConversation | undefined} */
  const conversation = state.conversations.get(book.id);
  if (!conversation) return;
  // 回退越过某一轮的提问边界或任何证据时，截断该轮及之后的对话，防止历史内容向模型剧透。
  const firstUnsafe = conversation.turns.findIndex(
    (turn) => outside({ chapter: turn.boundary.chapter, end: turn.boundary.offset }, book) ||
      turn.evidence.some((item) => outside(item, book)),
  );
  if (firstUnsafe !== -1) {
    conversation.turns = conversation.turns.slice(0, firstUnsafe);
    conversation.notice = {
      note: firstUnsafe === 0
        ? "已读位置已回退。请按当前进度重新提问。"
        : "已读位置已回退，超出当前进度的对话已清除。",
    };
  }
  // 保留轮次的检索详情也要移除当前不可打开的候选。
  for (const turn of conversation.turns) {
    for (const call of turn.retrieval.calls) {
      for (const [route] of searchRoutes) {
        const items = call.details[route];
        if (items?.some((item) => outside(item, book))) {
          call.details[route] = items.filter((item) => !outside(item, book));
          renderedTurns.delete(turn);
        }
      }
    }
  }
}

// 标签页间只通知书籍 ID。位置和版本以服务端为准，迟到的响应不能覆盖较新的标记。
const progressChannel = typeof BroadcastChannel === "function" ? new BroadcastChannel("book-agent-progress") : null;

/** @param {BookStatus} status */
function applyStatus(status) {
  const book = state.book;
  if (!book || book.id !== status.id || status.progress_revision < book.progress_revision) return;
  const prior = { chapter: book.progress_chapter, end: book.progress_offset };
  const moved = status.progress_revision !== book.progress_revision;
  const indexChanged = book.index_state !== status.index_state || book.indexed !== status.indexed;
  Object.assign(book, status);
  if (indexChanged) renderIndex();
  if (!moved) return;
  if (outside(prior, book)) {
    if (state.highlight && outside(state.highlight, book)) state.highlight = null;
    filterConversationForProgress(book);
    renderResult();
  }
  renderPosition();
  renderParagraphs();
}

async function syncStatus() {
  if (!state.book) return;
  try {
    applyStatus(await api(`${bookPath()}/status`));
  } catch {
    // 离线时保留页面，提问时服务端仍会校验本页的已读位置。
  }
}

progressChannel?.addEventListener("message", (event) => {
  if (event.data === state.book?.id) syncStatus();
});
window.addEventListener("focus", syncStatus);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) syncStatus();
});

/**
 * @param {MouseEvent} event
 * @returns {Promise<void>}
 */
async function markPosition(event) {
  if (!state.settingPosition || state.savingPosition || state.pending || !state.book || !state.chapter) return;
  if (!(event.target instanceof Element)) return;
  /** @type {HTMLParagraphElement | null} */
  const paragraph = /** @type {HTMLParagraphElement | null} */ (event.target.closest("p[data-start]"));
  if (!paragraph) return;
  /** @type {number | null} */
  const offset = clickedOffset(event, paragraph);
  if (offset === null) return;
  /** @type {string} */
  const bookId = state.book.id;
  /** @type {number} */
  const chapter = state.chapter.number;
  state.savingPosition = true;
  renderAskControls();
  try {
    /** @type {BookStatus} */
    const updated = await post(`${bookPath(bookId)}/progress`, { chapter, offset });
    progressChannel?.postMessage(bookId);
    if (state.book?.id !== bookId) return;
    setMarking(false);
    if (updated.progress_revision < state.book.progress_revision) return;
    applyStatus(updated);
    notify(`已标记第 ${chapter + 1} 节第 ${offset} 字之后。`);
  } catch (/** @type {unknown} */ error) {
    if (state.book?.id === bookId) notify((/** @type {Error} */ (error)).message, true);
  } finally {
    state.savingPosition = false;
    renderAskControls();
  }
}

/**
 * @returns {void}
 */
function renderIndex() {
  if (!state.book) return;
  $("index-status").hidden = false;
  showIndex($("index-status"), state.book);
  renderAskControls();
}

/**
 * @returns {void}
 */
function renderAskControls() {
  // 索引就绪才接受提问。等待问答和保存进度时，用按钮状态防止本页操作冲突。
  // 服务端还有独立的索引和进度检查，其他标签页的请求也会受约束。
  /** @type {boolean} */
  const ready = state.book?.index_state === "ready";
  /** @type {boolean} */
  const waiting = state.waitingBooks.has(state.book?.id);
  /** @type {BookConversation | undefined} */
  const conversation = state.book ? state.conversations.get(state.book.id) : undefined;
  /** @type {boolean} */
  const hasConversation = Boolean(conversation && (conversation.turns.length || conversation.notice));
  $("ask-reset").hidden = !hasConversation;
  $("ask-reset").disabled = waiting;
  $("question").disabled = !ready || waiting;
  $("ask-submit").disabled = !ready || waiting || state.savingPosition;
  $("mark-toggle").disabled = waiting || state.savingPosition;
  $("ask-submit-label").textContent = waiting ? "回答中…" : "提问";
  $("ask-hint").textContent = waiting
    ? "当前问答结束后可修改已读位置"
    : ready
    ? "基于已读原文 · 支持多轮追问"
    : state.book?.index_state === "outdated" ? "请先在书架更新索引"
    : state.book?.index_state === "failed" ? "请先重试建立索引" : "正在建立索引";
}

/**
 * @param {CitationOrigin | null} origin
 * @returns {void}
 */
function setCitationOrigin(origin) {
  state.citationOrigin = origin;
  $("return-to-reading").hidden = !origin;
}

/**
 * @param {PassageLocation} passage
 * @returns {void}
 */
function jumpTo(passage) {
  if (!state.chapter) return;
  // 第一次打开引用时保存起点。连续点多个引用也保留最初的章节和滚动位置。
  if (!state.citationOrigin) {
    setCitationOrigin({
      chapter: state.chapter,
      scrollTop: $("chapter-scroll").scrollTop,
      assistantOpen: state.assistantOpen,
    });
  }
  if (phoneLayout.matches) setPanels(false, false);
  showChapter(passage.chapter, { at: passage.start, citation: passage });
}

/**
 * @returns {void}
 */
function returnToReading() {
  /** @type {CitationOrigin | null} */
  const origin = state.citationOrigin;
  if (!origin) return;
  // 使用保存的章节对象和 scrollTop 即可原地还原。递增请求序号，使还在路上的引用请求失效。
  ++state.chapterRequest;
  setMarking(false);
  feedback($("chapter-status"), "");
  setCitationOrigin(null);
  renderChapter(origin.chapter, { scrollTop: origin.scrollTop });
  if (phoneLayout.matches && origin.assistantOpen) {
    setPanels(false, true);
    $("ask-toggle").focus({ preventScroll: true });
  } else {
    $("chapter-scroll").focus({ preventScroll: true });
  }
}

/** @param {string} group @returns {number[] | null} */
function citationNumbers(group) {
  // 限制展开量，避免模型意外生成的超长区间阻塞页面。
  if (group.length > 200) return null;
  /** @type {Set<number>} */
  const numbers = new Set();
  for (const part of group.slice(1, -1).split(/[,，]/)) {
    const range = /^(\d+)(?:\s*[-–]\s*(\d+))?$/.exec(part.trim());
    if (!range) return null;
    const start = Number(range[1]);
    const end = Number(range[2] ?? range[1]);
    if (!Number.isSafeInteger(end) || start < 1 || start > end || end - start >= 50) return null;
    for (let i = start; i <= end; i++) numbers.add(i);
    if (numbers.size > 50) return null;
  }
  return [...numbers];
}

/**
 * @param {string} answer
 * @param {Evidence[]} passages
 * @returns {HTMLParagraphElement}
 */
function answerText(answer, passages) {
  // 仅修改展示，连续追问仍传回模型原始回答。
  /** @type {HTMLParagraphElement} */
  const node = element("p", "ask-bubble answer-copy");
  const byNumber = new Map(passages.map((item) => [item.number, item]));
  const segments = answer.split(/(\[[\d\s,，–-]+\])/g);
  for (const [index, segment] of segments.entries()) {
    const numbers = index % 2 ? citationNumbers(segment) : null;
    if (!numbers || !numbers.some((n) => byNumber.has(n))) {
      node.append(segment);
      continue;
    }
    for (const n of numbers) {
      const passage = byNumber.get(n);
      const label = `[${n}]`;
      node.append(passage ? makeButton(label, "inline-source", () => jumpTo(passage)) : label);
    }
  }
  return node;
}

/**
 * @param {Evidence} item
 * @returns {HTMLDetailsElement}
 */
function citationEntry(item) {
  /** @type {HTMLDetailsElement} */
  const entry = element("details", "evidence-entry");
  /** @type {HTMLElement} */
  const title = element("summary", "", `[${item.number}] 第 ${item.chapter + 1} 节 · 块 ${item.block}`);
  /** @type {string} */
  const source = item.sources.length > 1 ? "最近原文 · 检索" : item.sources[0] === "recent" ? "最近原文" : "检索";
  title.append(element("span", "source-type", source));
  entry.append(title, element("p", "", item.text), makeButton("定位原文", "button secondary", () => jumpTo(item)));
  return entry;
}

/**
 * @param {string} label
 * @param {TracePassage[]} items
 * @returns {HTMLElement}
 */
function traceSection(label, items) {
  /** @type {HTMLElement} */
  const section = element("section", "trace-block");
  section.append(element("h4", "", `${label}（${items.length}）`));
  for (const [i, item] of items.entries()) {
    /** @type {string} */
    const score = typeof item.score === "number" ? ` · ${item.score.toFixed(4)}` : "";
    /** @type {string} */
    const line = `${item.rank ?? i + 1}. 第 ${item.chapter + 1} 节 · 块 ${item.block}${score}`;
    section.append(makeButton(line, "trace-row", () => jumpTo(item)));
  }
  return section;
}

/**
 * @param {RetrievalTrace} trace
 * @param {Evidence[]} evidence
 * @returns {HTMLDetailsElement}
 */
function retrievalDetails(trace, evidence) {
  // 轨迹中的候选自带位置。真正送入模型的原文用编号指向 evidence，避免在响应里重复存正文。
  /** @type {HTMLDetailsElement} */
  const details = element("details", "trace-details");
  /** @type {Map<number, Evidence>} */
  const passages = new Map(evidence.map((item) => [item.number, item]));
  details.append(element("summary", "", `检索详情 · 工具调用 ${trace.calls.length} 次`));
  for (const call of trace.calls) {
    /** @type {HTMLDetailsElement} */
    const item = element("details", "trace-search");
    /** @type {Record<string, unknown>} */
    const { keywords, query, max_chars, top_k } = call.arguments;
    /** @type {string} */
    const label = Object.hasOwn(toolLabels, call.tool) ? toolLabels[call.tool] : "工具调用";
    /** @type {string[]} */
    const parts = [label];
    if (call.tool === "read_recent") {
      if (typeof call.details.read_chars === "number" && typeof call.details.read_count === "number") {
        parts.push(`${call.details.read_chars} 字（${call.details.read_count} 块）`);
      } else if (typeof max_chars === "number") {
        parts.push(`${max_chars} 字`);
      }
    }
    if (Array.isArray(keywords)) parts.push(keywords.filter((word) => typeof word === "string").join("、"));
    if (typeof query === "string") parts.push(query);
    if (typeof top_k === "number") parts.push(`Top ${top_k}`);
    item.append(element("summary", "", parts.join(" · ")));
    if (call.error) item.append(element("p", "", call.error));
    for (const [key, route] of searchRoutes) {
      if (call.details[key]) item.append(traceSection(route, call.details[key]));
    }
    /** @type {Evidence[]} */
    const selected = call.evidence.map((number) => passages.get(number)).filter((item) => item !== undefined);
    if (selected.length) item.append(traceSection("送入模型的原文", selected));
    details.append(item);
  }
  return details;
}

/**
 * @param {AnswerTurn} turn
 * @param {boolean} revealAnswer
 * @returns {HTMLElement}
 */
function renderTurn(turn, revealAnswer) {
  /** @type {HTMLElement} */
  const container = element("section", "ask-turn");
  container.append(element("p", "ask-bubble answer-question", turn.question));
  /** @type {HTMLParagraphElement} */
  const answer = answerText(turn.answer, turn.evidence);
  answer.classList.toggle("answer-reveal", revealAnswer);
  container.append(answer);
  if (turn.evidence.length || turn.retrieval.calls.length) {
    /** @type {HTMLElement} */
    const sources = element("section", "answer-sources");
    sources.classList.toggle("answer-reveal", revealAnswer);
    if (turn.evidence.length) {
      const list = element("details", "evidence-list");
      list.append(
        element("summary", "", `送入模型的原文 · ${turn.evidence.length} 段`),
        ...turn.evidence.map(citationEntry),
      );
      sources.append(list);
    }
    sources.append(retrievalDetails(turn.retrieval, turn.evidence));
    container.append(sources);
  }
  return container;
}

// 保留先前轮次里已经展开的证据和检索详情。
/** @type {WeakMap<AnswerTurn, HTMLElement>} */
const renderedTurns = new WeakMap();

/**
 * @param {{revealAnswer?: boolean}} [options]
 * @returns {void}
 */
function renderResult({ revealAnswer = false } = {}) {
  // 依次渲染已有对话轮次、正在等待中的问题以及提示/错误气泡。
  /** @type {HTMLDivElement} */
  const panel = $("ask-result");
  /** @type {BookConversation | undefined} */
  const conversation = state.book ? state.conversations.get(state.book.id) : undefined;
  /** @type {AnswerTurn[]} */
  const turns = conversation?.turns ?? [];
  /** @type {AnswerNotice | null} */
  const notice = conversation?.notice ?? null;
  const oldTop = panel.scrollTop;
  const atBottom = panel.scrollHeight - panel.clientHeight - oldTop < 12;
  panel.replaceChildren();
  for (const [index, turn] of turns.entries()) {
    let content = renderedTurns.get(turn);
    if (!content) {
      content = renderTurn(turn, revealAnswer && index === turns.length - 1);
      renderedTurns.set(turn, content);
    } else {
      content.querySelectorAll(".answer-reveal").forEach((el) => el.classList.remove("answer-reveal"));
    }
    panel.append(content);
  }
  if (state.pending) {
    panel.append(
      element("p", "ask-bubble answer-question", state.pending.question),
      element("p", "ask-bubble ask-note", "正在查找证据并生成回答…"),
    );
  } else if (notice) {
    /** @type {string} */
    const noteClass = notice.error ? "ask-bubble ask-note ask-error" : "ask-bubble ask-note";
    panel.append(element("p", noteClass, notice.note));
  } else if (!turns.length) {
    panel.append(element("p", "ask-bubble ask-note", "标记已读位置后，你可以提问、连续追问，查看模型用到的原文，再跳回书中核对。"));
  }
  if (state.pending) {
    panel.scrollTop = panel.scrollHeight;
  } else if (revealAnswer && atBottom && panel.lastElementChild) {
    // 默认从本轮开头读起。问题很长时优先露出回答，用户在回看历史时保持原位置。
    const last = panel.lastElementChild;
    const answer = last.querySelector(".answer-copy");
    const anchor = answer && answer.getBoundingClientRect().top - last.getBoundingClientRect().top > panel.clientHeight / 2
      ? answer : last;
    panel.scrollTop += anchor.getBoundingClientRect().top - panel.getBoundingClientRect().top - 12;
  } else {
    panel.scrollTop = oldTop;
  }
  renderAskControls();
}

/**
 * @param {SubmitEvent} event
 * @returns {Promise<void>}
 */
async function submitQuestion(event) {
  event.preventDefault();
  /** @type {HTMLTextAreaElement} */
  const input = $("question");
  /** @type {string} */
  const draft = input.value;
  /** @type {string} */
  const question = draft.trim();
  /** @type {string | undefined} */
  const bookId = state.book?.id;
  if (!question || !bookId || state.waitingBooks.has(bookId) || state.savingPosition || state.book?.index_state !== "ready") return;
  // 浏览器只发一次 /ask，并随当前问题附带最近安全对话历史。
  if (state.settingPosition) setMarking(false);
  /** @type {BookConversation} */
  const conversation = ensureConversation(bookId);
  /** @type {ConversationTurn[]} */
  const history = conversation.turns.slice(-6).map((turn) => ({
    question: turn.question,
    answer: turn.answer,
    boundary: turn.boundary,
  }));
  conversation.notice = null;
  /** @type {PendingQuestion} */
  const pending = { question };
  state.waitingBooks.add(bookId);
  state.pending = pending;
  input.value = "";
  renderResult();
  try {
    /** @type {AskResponse} */
    const result = await post(`${bookPath(bookId)}/ask`, {
      question, history,
      boundary: { chapter: state.book.progress_chapter, offset: state.book.progress_offset },
    });
    // pending 的对象身份标识这次提交。切书或返回书架后，迟到的结果不接管界面。
    if (state.pending !== pending || state.book?.id !== bookId) return;
    conversation.turns.push({ ...result, question });
    conversation.notice = null;
  } catch (/** @type {unknown} */ error) {
    // 本页仍在等这次请求时才还原草稿，用户可以修改后重试，并保留此前已完成的对话轮次。
    if (state.pending === pending) {
      if (error instanceof ProgressChangedError) applyStatus(error.book);
      input.value = draft;
      conversation.notice = { note: (/** @type {Error} */ (error)).message, error: true };
    }
  } finally {
    state.waitingBooks.delete(bookId);
    if (state.pending === pending) {
      state.pending = null;
      if (state.book) filterConversationForProgress(state.book);
      renderResult({ revealAnswer: true });
    } else if (state.book?.id === bookId) {
      renderAskControls();
    }
  }
}

/** @returns {Provider} */
const selectedProvider = () => /** @type {Provider} */ ($("ai-provider").value);

function renderProvider() {
  if (!state.settings) return;
  const provider = selectedProvider();
  const profile = state.settings.profiles[provider];
  const compatible = provider === "openai";
  $("provider-hint").textContent = {
    openai: "使用支持 Chat Completions 的服务。更换地址时请重新填写密钥。",
    codex: "使用本机 Codex 登录。首次使用请在终端运行 codex login。",
    antigravity: "使用本机 agy 登录。首次使用请运行 agy login，用 agy models 查看可用模型。CLI 可能保留会话记录。",
  }[provider];
  $("base-url-row").hidden = !compatible;
  $("base-url").disabled = !compatible;
  $("base-url").value = profile.base_url;
  $("model-name").value = profile.model;
  $("model-name").placeholder = compatible ? "服务商提供的模型 ID" : "留空使用本机默认模型";
  $("api-key-row").hidden = !compatible;
  $("api-key").disabled = !compatible;
  // 换服务时清空密码框，未提交的密钥不能带到另一家服务。
  $("api-key").value = "";
  $("api-key").placeholder = profile.has_api_key ? "已保存，留空沿用" : "输入服务密钥";
  $("clear-key-row").hidden = !profile.has_api_key;
  $("clear-key").checked = false;
  feedback($("settings-status"), "");
}

async function openSettings() {
  try {
    /** @type {PublicSettings} */
    const settings = await api("/api/settings");
    state.settings = settings;
    $("ai-provider").value = settings.provider;
    renderProvider();
    if (!$("settings-dialog").open) $("settings-dialog").showModal();
  } catch (/** @type {unknown} */ error) {
    notify((/** @type {Error} */ (error)).message, true);
  }
}

function settingsInput() {
  return {
    provider: selectedProvider(), base_url: $("base-url").value,
    model: $("model-name").value, api_key: $("api-key").value,
    clear_key: $("clear-key").checked,
  };
}

let settingsRevision = 0;
function clearConnectionStatus() {
  settingsRevision++;
  feedback($("settings-status"), "");
}

async function testConnection() {
  if (!$("settings-form").reportValidity()) return;
  const revision = ++settingsRevision;
  $("test-connection").disabled = true;
  feedback($("settings-status"), "正在测试连接…");
  try {
    await post("/api/settings/test", settingsInput());
    if (revision === settingsRevision) feedback($("settings-status"), "连接成功，模型已回复。");
  } catch (/** @type {unknown} */ error) {
    if (revision === settingsRevision) feedback($("settings-status"), (/** @type {Error} */ (error)).message, true);
  } finally {
    $("test-connection").disabled = false;
  }
}

/**
 * @param {SubmitEvent} event
 * @returns {Promise<void>}
 */
async function saveSettings(event) {
  event.preventDefault();
  clearConnectionStatus();
  $("save-settings").disabled = true;
  try {
    state.settings = await post("/api/settings", settingsInput());
    $("api-key").value = "";
    $("settings-dialog").close();
    notify("模型设置已保存。");
  } catch (/** @type {unknown} */ error) {
    feedback($("settings-status"), (/** @type {Error} */ (error)).message, true);
  } finally {
    $("save-settings").disabled = false;
  }
}

// 页面事件入口。按钮只表达用户动作，状态变化与数据加载由上方的函数负责。
$("home-button").addEventListener("click", showShelf);
for (const button of document.querySelectorAll("[data-upload]")) {
  button.addEventListener("click", () => $("book-file").click());
}
$("book-file").addEventListener("change", () => upload($("book-file").files?.[0]));
$("settings-button").addEventListener("click", openSettings);
$("settings-close").addEventListener("click", () => $("settings-dialog").close());
$("settings-form").addEventListener("submit", saveSettings);
$("ai-provider").addEventListener("change", renderProvider);
$("settings-form").addEventListener("input", clearConnectionStatus);
$("settings-dialog").addEventListener("close", () => {
  clearConnectionStatus();
  $("api-key").value = "";
});
$("test-connection").addEventListener("click", testConnection);
$("toc-toggle").addEventListener("click", (event) => setPanels(!state.directoryOpen, phoneLayout.matches ? false : state.assistantOpen, event.detail === 0));
$("ask-toggle").addEventListener("click", (event) => {
  /** @type {boolean} */
  const opening = !state.assistantOpen;
  setPanels(phoneLayout.matches ? false : state.directoryOpen, opening, event.detail === 0);
  /** @type {HTMLTextAreaElement} */
  const input = $("question");
  if (opening && !input.disabled) input.focus({ preventScroll: true });
});
$("toc-close").addEventListener("click", (event) => {
  setPanels(false, state.assistantOpen, event.detail === 0);
  $("toc-toggle").focus();
});
$("ask-close").addEventListener("click", (event) => {
  setPanels(state.directoryOpen, false, event.detail === 0);
  $("ask-toggle").focus();
});
$("ask-reset").addEventListener("click", () => {
  if (!state.book || state.waitingBooks.has(state.book.id)) return;
  state.conversations.delete(state.book.id);
  renderResult();
  $("question").focus({ preventScroll: true });
});
$("drawer-scrim").addEventListener("click", (event) => {
  /** @type {HTMLButtonElement} */
  const target = state.directoryOpen ? $("toc-toggle") : $("ask-toggle");
  setPanels(false, false, event.detail === 0);
  target.focus();
});
phoneLayout.addEventListener("change", () => {
  if (state.view === "reader") setPanels(!phoneLayout.matches, !phoneLayout.matches);
});
$("mark-toggle").addEventListener("click", () => setMarking(!state.settingPosition));
$("return-to-reading").addEventListener("click", returnToReading);
$("chapter-text").addEventListener("click", markPosition);
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || $("settings-dialog").open) return;
  if (state.settingPosition) {
    setMarking(false);
    $("mark-toggle").focus();
  } else if (phoneLayout.matches && !($("drawer-scrim").hidden)) {
    $("drawer-scrim").click();
  }
});
$("previous-chapter").addEventListener("click", () => { if (state.chapter) showChapter(state.chapter.number - 1); });
$("next-chapter").addEventListener("click", () => { if (state.chapter) showChapter(state.chapter.number + 1); });
$("ask-form").addEventListener("submit", submitQuestion);
$("question").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) return;
  // 中文输入法确认候选词也可能产生 Enter。兼容用 229 报告组合输入的浏览器。
  if (event.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  /** @type {HTMLButtonElement} */
  const send = $("ask-submit");
  if (!event.repeat && !send.disabled) $("ask-form").requestSubmit(send);
});

/** @type {boolean} */
let polling = false;
// 只有出现 queued/building 才查询进度。前一次请求没结束时跳过这一拍，避免轮询积压。
setInterval(async () => {
  if (polling) return;
  polling = true;
  try {
    if (state.view === "shelf") {
      if (state.books.some((book) => book.index_state === "building" || book.index_state === "queued")) await refreshShelf();
    } else if (state.book && ["building", "queued"].includes(state.book.index_state)) {
      await syncStatus();
    }
  } catch {
    // 轮询失败时等下一次重试，例如服务暂时重启后可以继续刷新。
  } finally {
    polling = false;
  }
}, 1300);
(/** @type {Promise<BookStatus[]>} */ (api("/api/books"))).then((books) => {
  state.books = books;
  renderShelf();
}).catch((error) => feedback($("upload-status"), (/** @type {Error} */ (error)).message, true));
