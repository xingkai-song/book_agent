# 伴读原型实施计划

目标是交付可在本机运行并手动试用的 EPUB 阅读和真实 RAG 问答系统。

架构采用本地 Python HTTP 服务、SQLite 和浏览器页面。后台任务按批次保存 BGE 向量。问答以提交时的已读位置为边界，组装证据后调用用户配置的模型。

设计依据见 [原型设计](../../../.scratch/reading-prototype/spec.md)。

## 全局约束

- 以 EPUB 2 和 EPUB 3 正文为输入，约 400 字符、章内分块、字符级已读位置。
- 索引建立期间可阅读，索引就绪后开放问答。
- BM25 和向量各取最多 20 块，RRF 融合，BGE 重排取前 6 块。最近正文默认直接送入 5 块，边界块保留已读前缀；两个来源独立选取，合并后按原文位置去重。
- API Key 保存在项目根目录 `.env` 的 `BOOK_AGENT_API_KEY` 中，并可在设置页更新。项目通过 `.gitignore` 排除此文件。浏览器获得密钥是否配置的状态。阅读正文只按本轮问题的证据范围发送给用户选定的模型服务。
- 《冰与火之歌》只从上传入口进入验收流程。

## 任务 1 · 导入与字符位置

文件为 `reader/epub.py` 和 `reader/store.py`。前者产生书籍、章节、段落和检索块，后者在一个事务中导入书籍，保存进度和索引状态。

- [x] 用小型 EPUB 2、含同文件多个目录锚点的 EPUB 3、真实样书检查目录顺序、正文、同名章及字符偏移。
- [x] 实现 `parse_epub(data)` 与 `split_chapter(text)`。同一份标准化正文贯穿浏览、分块和引文定位。
- [x] 实现 `Store.import_book(data)`、`Store.book(book_id)`、`Store.chapter(book_id, chapter)` 和 `Store.mark(book_id, Position(chapter, offset))`。
- [x] 检查无效导入后已有书可读，重启后书籍和已读位置可恢复。

## 任务 2 · 索引与证据组装

文件为 `reader/index.py`、`reader/retrieval.py` 和 `reader/answers.py`。后台任务每批持久化向量和状态。证据组装输出实际发送列表及各路排名。

- [x] 检查进行中的索引在重启后从已保存块数继续，重试保留检查点。
- [x] 实现 `ModelRuntime.embed(texts)`、`ModelRuntime.rerank(question, passages)` 和 `IndexWorker`。默认从项目根目录的 `models/` 加载模型。
- [x] 实现 `retrieve(question, complete_blocks, runtime)` 和 `assemble_evidence(recent, ranked)`。用第 6 块第 230 字的例子验证半块只出现在直接上下文，且计入默认 5 块。
- [x] 实现 `AnswerService.ask(book_id, question)`。验证独立计数、合并后去重、传给 LLM 的顺序和进度回退时的结果作废。

## 任务 3 · 书架、阅读页和设置

文件为 `reader/server.py` 和 `reader/static/`。浏览器通过同源请求上传、切换正文、标记位置、查看索引、配置模型及提问。

- [x] 实现 API，覆盖无效 EPUB、索引未就绪、无已读证据、模型配置错误和模型请求失败。
- [x] 实现书架及首页上传、独立滚动的目录/正文/问答区、字符标记、按段落定位引文、检索详情和模型设置。
- [x] 验收连续切换、窄屏抽屉、键盘操作和换书后的状态隔离。
- [ ] 试用时在系统开启「减少动态效果」后检查抽屉和引用定位。代码通过浏览器的 `prefers-reduced-motion` 媒体条件响应此设置。

## 任务 4 · 本机验收

- [x] 用真实本地 BGE 和重排对两本短 EPUB 完成索引及检索。用本机测试服务核对 LLM 请求与页面证据一致，并在浏览器验证引用跳转。
- [x] 从浏览器上传《冰与火之歌》，检查 459 个阅读节、8,070 个检索块、后台进度及问答禁用。另验证八块检查点续建。
- [x] 提供启动命令和用户配置 LLM 的入口。
- [ ] 用户连接自己的 LLM 服务后，验证实质回答效果并反馈。

## 本机启动

首次在项目根目录准备 Python 环境时，使用 uv 安装依赖。

```sh
uv venv --python 3.12.16 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

确认 BGE-M3 和 BGE Reranker 的文件分别在项目的 `models/bge-m3/` 和 `models/bge-reranker-v2-m3/`，然后启动。

```sh
cd /Users/songxingkai/codespace/book_agent
.venv/bin/python -m reader.server
```

打开 [书伴](http://127.0.0.1:8765/)，通过书架上传 EPUB。进入「设置」填写模型服务的 Base URL、模型名和 API Key。

项目根目录的 `data/library.sqlite3` 保存书籍、进度和向量索引，`data/settings.json` 保存模型地址、模型名和直送块数。API Key 存在项目根目录的 `.env` 中。`data/`、`.env`、`.venv/` 和 `models/` 已加入 Git 忽略规则。
