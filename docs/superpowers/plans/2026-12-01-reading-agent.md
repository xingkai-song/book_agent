# 伴读问答 Agent 实施计划

**目标**　让模型在当前书籍的已读范围内主动检索并沿线索补查。

**架构**　`reader/answering.py` 定义公共接口和问答上下文。`reader/agent.py` 实现问答循环。`reader/answers.py` 实现现有书架和模型的适配。`reader/server.py` 负责 HTTP 路由与启动组装。

**技术**　Python、SQLite、OpenAI 兼容 Chat Completions、原生 JavaScript。

**规格**　`.scratch/reading-agent/spec.md`。

## 约束

- 提交时固定书籍和已读位置。工具参数只允许查询词。
- 最近已读块沿用当前设置，默认 5 块。一次问答的工具调用上限为 3。
- 原文编号、引用跳转和进度回退语义贯穿整个问答过程。

## 检查重点

- 首次模型请求只带设置指定的最近原文。第一次混合检索使用模型给出的查询。
- 多个工具调用出现在同一模型响应时逐个计数。无效参数和超额调用不触发检索。
- 同一原文被再次检索时沿用编号。已读位置在本轮问答期间推进或回退时仍执行既定边界。
- 达到上限或找不到证据时可正常结束。旧的 `ask` 成功字段与错误状态码继续可用。
- 检索详情按搜索显示。引用点击能定位原文，回退后历史结果按原逻辑收起或裁剪。

## 实施

- [x] 定义 `Answerer.ask()` 和 `QuestionContext`，让 `ReaderServer` 通过接口接收问答实现。
- [x] 在 `LibraryQuestions.open()` 组装本轮已读范围、检索、进度检查和模型请求回调。
- [x] 实现 `ReadingAgent.ask()`，验证只开放搜索、编号稳定、限额和模型结束条件。
- [x] 将问答检索详情更新为按搜索展示，继续用已有原文定位逻辑。
- [x] 使用 `.venv/bin/python -B -m unittest discover -s tests -v`，通过本地模型替身和隔离 SQLite 验证真实 `/ask` 路由。用浏览器验证前端检索详情、引用跳转、返回阅读位置和回退后收起答案。
