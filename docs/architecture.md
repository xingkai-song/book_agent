# 书伴多人版架构

[设计决策](adr/0004-multi-user-reading.md) · [部署与恢复](deployment.md) · [试运行记录](../.scratch/multi-user/verification.md)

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

Web 只负责验证身份、处理读写和接收任务。两个 Worker 按角色独立运行，每进程一次处理一个任务。增加副本即可限制或扩大在途任务数。BGE 在一个常驻进程内懒加载两套模型，连续四批在线请求后优先处理一批正在等待的建库请求。首次加载、长书全量向量读取和供应商响应都可能影响等待时间。

## 从源码找入口

| 位置 | 责任 |
| --- | --- |
| [启动与设置](../shuban/settings.py)、[路由](../shuban/urls.py) | Django、Session、CSRF、数据库、私有文件、管理站和 HTTP 接口 |
| [账号](../shuban/accounts.py)、[书架](../shuban/shelf.py) | 邀请注册、条目授权、去重、配额、进度版本与回退 |
| [模型定义](../shuban/models.py)、[迁移](../shuban/migrations/) | 私人条目和共享书籍、会话、任务、模型目录、凭据、调用记录 |
| [任务租约](../shuban/leases.py)、[建库](../shuban/indexing.py) | 行锁、领取版本、续租、解析、批次提交与索引切换 |
| [问答接口](../shuban/questions.py)、[执行](../shuban/answering.py) | 请求去重、额度预留、历史恢复、生成和结算 |
| [已读存储](../shuban/read_store.py)、[策略](../reader/strategies/base.py) | 只读快照、混合检索和回答。工具仍通过 [ToolSession](../reader/tools/) 校验证据 |
| [推理](../shuban/inference.py)、[模型目录](../shuban/providers.py) | 受限的内网编码和重排，与外部回答服务分开管理 |
| [登录与切换账号](../frontend/src/app/Session.tsx)、[问答](../frontend/src/features/conversation/useConversation.ts) | 清空上一账号状态、按书保留草稿、加载服务端会话、轮询结果 |
| [旧同步服务](../reader/web/)、[旧书库](../reader/library/_store.py) | 留给历史实验和回归测试。公网进程使用 Django，忽略项目根目录的单机配置 |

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
| `GET /api/questions/{id}` | 状态、当前书架条目及可见结果。状态有 queued、retrieving、generating、completed、failed、cancelled、uncertain |
| `GET /api/books/{entry}/conversations`、`GET /api/conversations/{id}` | 历史会话列表、单个会话的可见问答与引用 |
| `GET /api/models` | 平台可用模型及供应商名称。未配置平台凭据时返回空列表，不影响 BYOK |
| `GET/POST /api/me/keys` | 列出或新增本人 BYOK 配置。新增传 `base_url`、`model`、`api_key`。返回编号、版本、地址、模型 ID 和密钥尾号 |
| `PUT/DELETE /api/me/keys/{id}`、`POST /api/me/keys/{id}/test` | 都要携带当前 `version`。修改时提交地址及模型 ID，仅在地址未变时可省略密钥。测试只发送固定短消息 |

浏览器只保存按账号区分的费用来源及平台模型编号或个人配置版本。页面中的草稿随账号退出清除。问答与证据在服务端保存。提问接口不接受历史、系统提示、供应商 URL、密钥或用于认领书籍的摘要。

BYOK 配置归属当前账号，管理站仅维护平台模型。问答入队及发送前均按账号和配置版本查询，修改或删除后旧版本失效。连接测试和正式问答共用 [公网连接检查](../reader/llm/_public.py)。管理站中个人调用只显示 BYOK、自定义和用量信息，不展示个人地址、模型 ID 和密钥。
