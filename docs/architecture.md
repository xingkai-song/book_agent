# 书伴多人版架构

[多人版决策](adr/0004-multi-user-reading.md) · [问答执行决策](adr/0005-question-execution.md) · [部署与恢复](deployment.md) · [试运行记录](../.scratch/multi-user/verification.md)

## 代码边界

书伴是模块化单体。Web、索引 Worker、问答 Worker 和 BGE 进程使用同一套后端代码。Web 接收请求，Worker 领取数据库任务，BGE 通过内网 HTTP 提供编码和重排。伴读策略在问答 Worker 进程内执行。

| 位置 | 职责 |
| --- | --- |
| [前端](../frontend/src/features/) | 书架、阅读器、伴读会话、模型设置。构建到 `frontend/dist/` |
| [配置与 HTTP](../backend/config/) | Django 入口、路由、身份和错误响应。各业务包的 `views.py` 负责解析请求和调用业务函数 |
| [应用用例](../backend/application/) | 协调上传、进度回退、提问、建库、执行、结算和恢复的事务边界 |
| [账号](../backend/accounts/) · [书库](../backend/library/) | 邀请与配额、私人书架条目、共享正文、索引、已读快照 |
| [会话](../backend/conversation/) · [供应商](../backend/providers/) · [计费](../backend/billing/) | 问答状态与可见历史、平台目录和 BYOK 配置、按步骤预留与结算 |
| [伴读引擎](../backend/engine/) | `domain` 定义阅读坐标和块，`ports` 定义存储、推理与模型消息协议，`parsers` 解析 EPUB，`retrieval` 排序，`tools` 取证，`strategies` 编排，`validation` 校验 |
| [Worker](../backend/workers/) · [基础设施](../backend/infrastructure/) | 领取与续租、调度、BGE、外部模型客户端、脱敏日志 |

各业务包在自己的 `models.py` 定义模型，[统一模型入口](../backend/models.py) 供 Django 发现。继续使用一个 Django 应用、一个迁移序列和同一 PostgreSQL 库。[应用标签](../backend/apps.py) 保留 `shuban` 以兼容表名、迁移记录和权限，部署变量沿用 `SHUBAN_` 前缀。

[架构测试](../tests/unit/test_architecture.py) 检查业务依赖方向和引擎跨包导入。引擎只依赖公开协议，不能引入 Django、数据库、BGE 权重或其他后端业务模块。只有离线迁移命令读取旧 SQLite 书架。

## 服务怎样协作

```mermaid
flowchart LR
  browser[React 阅读器] -->|HTTPS| nginx[Nginx]
  nginx -->|同域 API| web[Django]
  web --> pg[(PostgreSQL)]
  web --> files[(私有原书存储)]
  index[索引 Worker] --> files
  index --> pg
  qa[问答 Worker] --> pg
  index -->|小批量正文| bge[BGE 推理进程]
  qa -->|已读前缀、查询和候选| bge
  qa -->|安全历史与编号证据| llm[平台模型或个人 BYOK 服务]
  web -->|BYOK 连接测试| llm
```

Web 只负责验证身份、处理读写和接收任务。两个 Worker 按角色独立运行，每进程一次处理一个任务。增加副本即可限制或扩大在途任务数。BGE 在一个常驻进程内懒加载两套模型，同优先级队首的编码请求可合并到最多 128 段。连续四批在线请求后优先处理一批等待中的建库请求。超时的排队请求会被撤销，已经开始的推理会自然结束。

## 一轮问答如何执行

1. [提问接口](../backend/conversation/views.py) 解析字段。[提交用例](../backend/application/questions.py) 锁定用户配额和书架条目，按账号和请求编号去重。新问题固定已读范围、索引版本、策略版本、调用预算及模型配置，在同一事务里写入问答轮次和调用预留。
2. [问答 Worker](../backend/workers/qa.py) 只领取索引版本相同且[策略注册表](../backend/engine/strategies/registry.py) 支持的任务。[租约](../backend/infrastructure/queue/leases.py) 每次领取递增版本，旧进程不能覆盖新进程的结果。
3. [执行用例](../backend/application/answering.py) 取得安全历史，向策略注入 [PostgreSQL 已读快照](../backend/library/read_store.py)、推理客户端和[模型调用函数](../backend/application/model_calls.py)。默认 [base 策略](../backend/engine/strategies/base.py) 调用最近原文和混合检索工具。没有证据时直接生成缺少依据的结果。
4. [模型配置服务](../backend/providers/services.py) 在发送前复核版本。[调用记录](../backend/billing/services.py) 逐步预留、发送、结算。模型网络请求在事务外运行。分步策略中断时，只有同一轮、同一序号和同一请求摘要才能复用已结算响应。
5. [发布用例](../backend/application/execution.py) 将通过校验的结果暂存，释放未用额度并清掉中间响应。复核账号、条目与进度后才对外展示。[恢复用例](../backend/application/recovery.py) 直接发布已暂存结果，包括无证据回答。已经登记发送且结果不明的任务转入人工核实。
6. 浏览器分别管理[会话历史](../frontend/src/features/conversation/useConversationHistory.ts)和[提问任务](../frontend/src/features/conversation/useQuestionTask.ts)。响应丢失时在当前页面原样重试沿用请求编号。连续前进保留当前会话，回退或跳过进度版本时重新加载。切换账号时清空本地会话状态。

| 问答状态 | 下一步 |
| --- | --- |
| `queued` | 等待兼容 Worker 领取 |
| `retrieving` | 取证或重放已保存步骤。可以进入生成或直接暂存 |
| `generating` | 当前步骤已登记发送。收到响应并记账后回到取证阶段，失联且租约过期时进入 `uncertain` |
| `staged` | 最终结果已经校验，仍对外隐藏。恢复只需发布 |
| `completed` | 对当前账号可见。进度回退或移除书籍仍可作废 |
| `uncertain` | 等待核实账单，不自动补发。核实后若没有可展示结果则标为 `failed` |
| `failed`、`cancelled` | 结束本轮。已发送的调用可独立结算 |

## 已读检索与缓存

[建库用例](../backend/application/indexing.py) 按章内字符坐标分块，分批提交向量，全部完成后才切换可用索引。每个 Worker 的[完整块缓存](../backend/library/block_cache.py) 按就绪索引隔离，最多 8 个条目、估算容量 32 MiB。读者进度较早时，按块终点截断缓存。跨界块每轮只从 PostgreSQL 读取已读前缀，单独编码。

[混合检索](../backend/engine/retrieval/_search.py) 按正文内容复用词频，按向量字节复用矩阵页。文档频率、平均长度和排名只基于本轮候选计算。词频最多缓存 1,024 块，向量最多缓存 32 页，每页 128 块。超过缓存范围仍正常扫描。工具取证和最终结果校验独立进行，每批一次查询，同时检查块坐标和章节原文。

## 示例流程

小陈和小林各自上传同一版《冰与火之歌》。服务端先把每次上传写入私有临时文件并计算完整 SHA-256，再登记对象、书籍和私人条目。两人分别得到不同 UUID。后台先提交章节和段落，随后分批提交向量。正文准备完成即可翻章。全部块校验通过后开放问答。重复上传保留本人的原进度。

小陈标记到第 10 节时提问。系统固定这次的边界和模型选择，获取最近六轮安全历史，读取约 2,000 字最近已读原文，并对当前问题做 BM25 和向量检索。两路各取最多 20 个候选，经过 RRF 和重排选出最多 6 块，再与最近原文去重。没有可用证据时直接释放预留。模型自由生成的文字仍可能超出证据，结构化边界检查无法判定全部语义剧透。

小陈切到手机回退进度时，服务端在同一事务内递增版本、截断越界历史、取消相关任务。已发送的调用保留用量记录。原页面在恢复可见或下一次同步时更新。小林的进度、对话和密钥不变。

## HTTP 约定

所有私有接口使用同域 Session。先访问 `GET /api/me` 获取 CSRF Cookie，写操作把值放入 `X-CSRFToken`。未登录访问个人数据返回 401，资源不存在或属于他人返回 404，配额不足返回 429。进度和章节号均从 0 开始，字符偏移按 Unicode 码点计算，证据采用左闭右开区间。

| 方法和路径 | 输入或结果 |
| --- | --- |
| `POST /api/auth/register`、`/login`、`/logout` | 用户名、密码，注册另需一次性 `invite`。退出清理 Session |
| `GET /api/books`、`POST /api/books` | 本人书架。上传原始 EPUB 字节，类型为 `application/epub+zip`，返回 202 |
| `GET /api/books/{entry}` 及 `/status`、`/chapters/{n}`、`/cover` | 目录、状态、正文和封面。以 `chapter_count > 0` 判断可读，以 `index_state == ready` 判断可问答 |
| `PUT /api/books/{entry}/progress` | `chapter`、`offset`、`progress_revision`。冲突返回 409 和 `progress_changed`、最新 `book` |
| `POST /api/books/{entry}/retry`、`DELETE /api/books/{entry}` | 重试建库、从个人书架移除 |
| `POST /api/books/{entry}/questions` | `question`、`request_id`（UUID）、可选 `conversation_id`、`progress_revision`。平台传 `source=platform` 和 `model_id`，BYOK 传 `source=personal` 和 `profile_version`。成功返回 202 和任务、会话编号 |
| `GET /api/questions/{id}` | 状态、当前书架条目及可见结果。默认含检索详情，轮询使用 `?compact=1` 省略检索轨迹 |
| `GET /api/books/{entry}/conversations`、`GET /api/conversations/{id}` | 历史会话列表、单个会话最近 20 轮。返回 `before` 游标，使用 `?compact=1&before={uuid}` 取更早一页，页内按时间正序 |
| `GET /api/models` | 平台可用模型及供应商名称。未配置平台凭据时返回空列表，不影响 BYOK |
| `GET/POST /api/me/keys` | 列出或新增本人 BYOK 配置。新增传 `base_url`、`model`、`api_key`。返回编号、版本、地址、模型 ID 和密钥尾号 |
| `PUT/DELETE /api/me/keys/{id}`、`POST /api/me/keys/{id}/test` | 都要携带当前 `version`。修改时提交地址及模型 ID，仅在地址未变时可省略密钥。测试只发送固定短消息 |

浏览器只保存按账号区分的费用来源及平台模型编号或个人配置版本。页面中的草稿随账号退出清除。问答与证据在服务端保存。提问接口不接受历史、系统提示、供应商 URL、密钥或用于认领书籍的摘要。

BYOK 配置归属当前账号，管理站仅维护平台模型。问答入队及发送前均按账号和配置版本查询，修改或删除后旧版本失效。连接测试和正式问答共用 [公网连接检查](../backend/infrastructure/llm/_public.py)。管理站中个人调用只显示 BYOK、自定义和用量信息，不展示个人地址、模型 ID 和密钥。
