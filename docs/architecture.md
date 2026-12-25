# 书伴（`book_agent`）架构说明

书伴是一个本地运行的 **无剧透 EPUB 小说伴读应用**，采用零第三方 Web 框架的**模块化单体（Modular Monolith）**架构：每个能力域独占一个 `reader/` 子包，通过 `__init__.py` 暴露最小对外接口，内部实现收敛在 `_*` 私有文件中。

---

## 一、目录结构与分层职责

```text
book_agent/
├── pyproject.toml                      # PEP 621 项目声明、直接依赖、CLI 入口与工具配置
├── uv.lock                             # 完整可复现依赖锁文件
├── .python-version                     # 固定 Python 版本（3.12）
├── GLOSSARY.md                         # 领域术语表
├── docs/
│   ├── adr/0001-modular-monolith-architecture.md
│   └── architecture.md
├── reader/
│   ├── server.py                       # [Composition Root] CLI 解析、service.lock、依赖组装与启动
│   ├── library/                        # [Layer 1] 书库与已读边界（EPUB 解析、切块、SQLite 存储与进度锁）
│   ├── retrieval/                      # [Layer 1] 检索与后台建库（bge-m3/reranker 运行时、IndexWorker、BM25/向量/RRF）
│   ├── llm/                            # [Layer 1] 模型配置、OpenAI 兼容接口、Codex SDK 和 Antigravity CLI
│   ├── tools/                          # [Layer 2] 可插拔伴读工具（Tool、ToolSession、ReadingContext、4 个内置工具工厂）
│   ├── strategies/                     # [Layer 3] 独立问答策略与编排（每文件一套完整策略，当前含 base baseline）
│   └── web/                            # [Layer 4] HTTP 路由、安全响应头与原生浏览器前端（static/）
└── tests/
    ├── fixtures.py                     # 共用测试夹具（内存 EPUB 构造、替身运行时与 Mock 模型服务）
    ├── unit/                           # 模块白盒/灰盒单元测试 + AST 架构守卫
    ├── integration/                    # HTTP API 全量集成测试 + 问答策略集成测试
    └── e2e/                            # 真实 Chromium 浏览器端到端测试（playwright-cli）
```

### 分层依赖规则（严格单向无环）

| 层级 | 模块 | 允许依赖的下层对外接口 |
| --- | --- | --- |
| Layer 1 | `reader.library` | 无（仅 Python 标准库） |
| Layer 1 | `reader.llm` | 无内部依赖。使用 `python-dotenv`，按需在独立进程加载 `openai-codex` 或调用本机 `agy` |
| Layer 1 | `reader.retrieval` | `reader.library`（并按需懒加载 `numpy` / `FlagEmbedding` / `torch`） |
| Layer 2 | `reader.tools` | `reader.library`, `reader.retrieval`, `reader.llm` |
| Layer 3 | `reader.strategies` | `reader.library`, `reader.retrieval`, `reader.llm`, `reader.tools` |
| Layer 4 | `reader.web` | `reader.library`, `reader.retrieval`, `reader.llm`, `reader.strategies` |
| Root | `reader.server` | `reader.library`, `reader.retrieval`, `reader.llm`, `reader.strategies`, `reader.web` |

---

## 二、核心模块对外接口速查

- **`reader.library`**：`Store`, `Position`, `Block`, `BookStatus`, `BookContents`, `ChapterEntry`, `ChapterBody`, `Paragraph`, `IndexState`, `BookFormatError`, `UnknownBook`, `IndexUnavailable`, `ProgressLocked`
- **`reader.retrieval`**：`ModelRuntime`, `RetrievalRuntime`, `IndexWorker`, `Device`, `RankedCandidate`, `SearchDetails`, `SearchResult`, `retrieve_keywords`, `retrieve_vectors`, `retrieve`
- **`reader.llm`**：`SettingsFile`, `Settings`, `PublicSettings`, `Provider`, `API_KEY_ENV`, `ModelPayload`, `ModelMessage`, `ToolCall`, `ToolFunction`, `ToolSchema`, `ModelRequestError`, `request_model`
- **`reader.tools`**：`Tool`, `ToolSession`, `ReadingContext`, `Evidence`, `ModelPassage`, `RetrievalTrace`, `ToolRecord`, `BudgetUsage`, `InvalidToolArguments`, `make_read_recent_tool`, `make_keyword_search_tool`, `make_vector_search_tool`, `make_hybrid_search_tool`, 参数解析辅助与常量
- **`reader.strategies`**：`Answerer`, `BaseStrategy`, `ConversationTurn`, `ReadingResult`, `ReadingBoundary`, `ReadingErrorPayload`, `ReadingAnswerError`, `StrategyName`, `available_strategies`, `create_strategy`, `filter_safe_history`
- **`reader.web`**：`ReaderServer`（挂载静态资源位于 `reader/web/static/`）

---

## 三、HTTP API 概要

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/`, `/app.js`, `/style.css` | 返回原生单页前端资源 |
| `GET` | `/api/books` | 获取书架书籍列表与索引进度 |
| `POST` | `/api/books` | 导入无 DRM 的 EPUB（`application/epub+zip`）并唤醒后台建库 |
| `GET` | `/api/books/{id}` | 获取单本书状态与章节目录 |
| `GET` | `/api/books/{id}/status` | 获取索引版本、状态、已完成块数、已读位置及其写入序号 |
| `GET` | `/api/books/{id}/cover` | 获取封面图片 |
| `GET` | `/api/books/{id}/chapters/{n}` | 读取第 `n` 章正文与段落字符坐标 |
| `POST` | `/api/books/{id}/progress` | 更新字符级已读位置（问答期间同书返回 `409`） |
| `POST` | `/api/books/{id}/retry` | 重试失败的向量索引任务 |
| `POST` | `/api/books/{id}/ask` | 在固定已读范围内回答问题，支持 `history` 多轮追问和 `boundary` 位置校验 |
| `GET` / `POST` | `/api/settings` | 读取公开配置 / 保存 `settings.json` 与 `.env` 中的 Key |
| `POST` | `/api/settings/test` | 用表单中的临时配置发送固定测试消息，不保存设置，不发送书籍内容或对话 |

---

## 四、索引与问答边界

- 日常书架使用 `data/library.sqlite3`。独立评测使用 `.scratch/reading-evaluation/eval_store/library.sqlite3`。两处各自保存阅读进度和向量，重建其中一处不会更新另一处。
- 改变正文筛选、分块规则或向量模型时递增 `CURRENT_INDEX_VERSION`。缺少版本记录的旧书按 v1 处理。过期索引显示 `outdated`，仍可阅读，问答暂停。重新上传同一份 EPUB 时，服务按文件哈希识别原书，核对各章正文后重新切块并排队建库。正文不一致时事务回滚，保留原书和进度。当前版本的书重复上传不会清空已完成的批次。
- MPS 建库时，编码器内部按 16 块分批推理。后台默认一次提交 160 块，若已有其他书可提问则一次提交 32 块，减少问答等候时间。CPU 默认一次提交 16 块。
- 阅读界面保留目录与章标题。模型片段、问答证据和检索候选均不携带独立的标题字段。正文里的标题文字与其他正文一样截断到已读位置。
- 保存已读位置时，服务递增 `progress_revision`。浏览器通过 `BroadcastChannel` 通知其他标签页重读状态，恢复焦点或重新可见时也会刷新。各标签页独立保存对话和浏览位置，回退时清除超出已读范围的对话。
- 前端提问携带 `boundary`，其中 `chapter` 和 `offset` 从 0 开始计数。服务在锁定本书进度后校验位置。若不一致，返回 HTTP 409、`code=progress_changed` 和最新的 `book`，不调用检索或模型。前端保留草稿，读者确认后可再次发送。未传 `boundary` 的调用沿用服务端已读位置。
- 原文证据默认折叠。回答中的 `[1,2]`、`[1，3]`、`[5-8,10]` 按本轮证据编号展开为可点击引用，追问历史保留模型原文。

## 五、AI 设置

从书架或阅读页进入「设置」，选择 AI 服务，按需填写模型名和密钥。点击「测试连接」会向所选服务发出一次真实请求，可能消耗额度。点击「保存设置」后，后续提问使用所选服务，无需重建索引。切换服务后继续追问时，所选服务会收到经过已读位置过滤的历史对话。

| 服务 | `provider` | 认证和模型 |
| --- | --- | --- |
| OpenAI 兼容接口 | `openai` | 沿用 Base URL、模型 ID 和 `.env` 中的 `BOOK_AGENT_API_KEY`。支持 Chat Completions |
| [Codex SDK](https://developers.openai.com/codex/sdk/) | `codex` | 使用本机 Codex 登录。需要时在终端执行 `codex login`，模型名留空使用默认模型 |
| [Antigravity CLI](https://antigravity.google/docs/cli/headless/) | `antigravity` | 复用本机 `agy login` 登录。模型名可留空使用 CLI 默认模型，也可填写 `agy models` 列出的 ID。无需 Gemini API Key |

服务端为三种服务分别保存模型名。旧设置缺少 `provider` 时沿用 OpenAI 兼容接口。密钥框留空会保留该服务的密钥，勾选清除只影响当前服务。更改兼容接口地址时需要重新输入密钥。浏览器只收到密钥是否存在的标记。

Codex 和 Antigravity 只接收伴读策略准备好的文本消息。每次请求在独立临时目录中新建会话，限时 90 秒。Codex 使用临时线程，限制文件访问，禁用命令、插件、已配置的 MCP 服务、联网搜索和记忆。Antigravity 通过标准输入传入单轮消息，禁止文件读写、命令、网址和 MCP 操作，丢弃包含工具调用的回答。CLI 可能在本机保留会话记录，书伴不会续用这些会话。两种服务返回的文字沿用原有的证据编号和引用跳转。用于批量评测的 `run_eval.py` 代理及裁判仍使用 OpenAI 兼容配置。

## 六、运行与测试

同步环境依赖：
```bash
uv sync --locked
```

启动服务（任选其一）：
```bash
uv run book-agent --strategy base --port 8765
.venv/bin/python -m reader.server --strategy base --port 8765
```

运行全部测试（单元测试 + 集成测试 + 浏览器 E2E 测试）：
```bash
.venv/bin/python -B -m unittest discover -s tests -v
```

单独运行某一层测试或前端语法校验：
```bash
.venv/bin/python -B -m unittest discover -s tests/unit -v
.venv/bin/python -B -m unittest discover -s tests/integration -v
.venv/bin/python -B -m unittest discover -s tests/e2e -v
node --check reader/web/static/app.js
```
