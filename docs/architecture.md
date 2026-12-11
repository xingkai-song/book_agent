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
│   ├── llm/                            # [Layer 1] 模型配置与请求客户端（settings.json + .env、OpenAI 兼容请求）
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
| Layer 1 | `reader.llm` | 无（仅标准库 + `python-dotenv`） |
| Layer 1 | `reader.retrieval` | `reader.library`（并按需懒加载 `numpy` / `FlagEmbedding` / `torch`） |
| Layer 2 | `reader.tools` | `reader.library`, `reader.retrieval`, `reader.llm` |
| Layer 3 | `reader.strategies` | `reader.library`, `reader.retrieval`, `reader.llm`, `reader.tools` |
| Layer 4 | `reader.web` | `reader.library`, `reader.retrieval`, `reader.llm`, `reader.strategies` |
| Root | `reader.server` | `reader.library`, `reader.retrieval`, `reader.llm`, `reader.strategies`, `reader.web` |

---

## 二、核心模块对外接口速查

- **`reader.library`**：`Store`, `Position`, `Block`, `BookStatus`, `BookContents`, `ChapterEntry`, `ChapterBody`, `Paragraph`, `IndexState`, `BookFormatError`, `UnknownBook`, `IndexUnavailable`, `ProgressLocked`
- **`reader.retrieval`**：`ModelRuntime`, `RetrievalRuntime`, `IndexWorker`, `Device`, `RankedCandidate`, `SearchDetails`, `SearchResult`, `retrieve_keywords`, `retrieve_vectors`, `retrieve`
- **`reader.llm`**：`SettingsFile`, `Settings`, `PublicSettings`, `API_KEY_ENV`, `ModelPayload`, `ModelMessage`, `ToolCall`, `ToolFunction`, `ToolSchema`, `ModelRequestError`, `request_model`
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
| `GET` | `/api/books/{id}/status` | 轮询索引状态与已完成块数 |
| `GET` | `/api/books/{id}/cover` | 获取封面图片 |
| `GET` | `/api/books/{id}/chapters/{n}` | 读取第 `n` 章正文与段落字符坐标 |
| `POST` | `/api/books/{id}/progress` | 更新字符级已读位置（问答期间同书返回 `409`） |
| `POST` | `/api/books/{id}/retry` | 重试失败的向量索引任务 |
| `POST` | `/api/books/{id}/ask` | 在固定已读范围内运行伴读策略回答问题（支持携带可选 `history` 多轮追问） |
| `GET` / `POST` | `/api/settings` | 读取公开配置 / 保存 `settings.json` 与 `.env` 中的 Key |

---

## 四、运行与测试

同步环境依赖：
```bash
uv sync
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
