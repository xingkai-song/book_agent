# ADR 0001: 模块化单体分层架构、可插拔工具与策略自有编排

- 状态：已采纳
- 日期：2026-12-08

## 背景

第一版伴读应用将全部功能平铺在 `reader/` 下，并把通用模型循环放在根目录 `agent.py`、把工具实现/配置管理/模型请求与全部策略分支揉在 `reader/answers.py` 中：

1. 根目录 `agent.py` 既不是独立的底层基础设施，又把单一的 `for turn` 循环强加给所有问答逻辑；
2. 伴读工具闭包与参数 schema 写死在 `ReadingAnswers.ask()` 内，预算类别也硬编码为 `recent` / `search`；
3. `fixed` 与 `tools` 策略通过 `if fixed:` 交织在同一个类中，难以对比、演进或尝试新的编排范式（如计划-执行、多跳核验等）；
4. 模块间缺少显式的内外边界，调用方可以直接 import 内部实现文件。

## 决策

将应用重构为**严格分层的模块化单体（Modular Monolith）**：

1. **按业务能力分包 + 内外隔离**：
   - 每个子包（`reader/library/`、`reader/retrieval/`、`reader/llm/`、`reader/tools/`、`reader/strategies/`、`reader/web/`）都是一个深模块；
   - 内部实现放在下划线开头的私有模块（`_*`），子包根目录 `__init__.py` 通过 `__all__` 声明唯一对外接口；
   - 跨包禁止导入私有模块（`from reader.<other>._*`），并由静态 AST 架构测试强制守护。

2. **单向分层依赖（DAG）**：

```mermaid
flowchart TD
    server["reader/server.py (总装入口)"]
    web["reader/web/ (HTTP 接入与静态页面)"]
    strategies["reader/strategies/ (独立策略与编排)"]
    tools["reader/tools/ (可插拔工具与会话)"]
    retrieval["reader/retrieval/ (索引与检索算法)"]
    llm["reader/llm/ (配置与 OpenAI 客户端)"]
    library["reader/library/ (书库、EPUB、已读边界)"]

    server --> web
    server --> strategies
    server --> retrieval
    server --> llm
    server --> library
    web --> strategies
    web --> retrieval
    web --> llm
    web --> library
    strategies --> tools
    strategies --> retrieval
    strategies --> llm
    strategies --> library
    tools --> retrieval
    tools --> llm
    tools --> library
    retrieval --> library
```

3. **移除根目录 `agent.py`，编排归属策略**：
   - 不同的编排方式本身是伴读问答的核心实验演进单位；
   - `reader/strategies/` 下每个策略独占一个独立文件（如 `fixed.py`、`tools.py`），各自完整拥有自己的 **Prompt + 工具组合 + 预算分配 + 编排循环**；
   - 策略对外统一实现 `Answerer.ask(book_id, question)` 契约，HTTP 层与总装入口无感知切换。

4. **可插拔的伴读工具**：
   - `reader/tools/` 提供 `Tool` 数据类、`ReadingContext`（统一封装已读边界与块缓存）以及开放式 `ToolSession(tools, context, budgets=...)`；
   - 策略或实验方可以通过传入工具列表与自定义预算字典按需插拔工具，无需修改编排器或底座模块。

## 后果

- **正面**：职责单一、依赖清晰、静态可检查；新增或改造工具、新增编排策略均具备高局部性；
- **代价**：新增策略文件如同样采用多轮工具循环，需要自行维护几十行循环逻辑（刻意保留局部重复，避免把实验性的编排强行耦合到共享框架）。

## 扩展指引

- **新增工具**：在 `reader/tools/` 中定义返回 `Tool` 的工厂函数并在 `__init__.py` 导出，随后在目标策略中将其加入工具列表并配置对应预算键即可；
- **新增策略**：在 `reader/strategies/` 下新建 `<name>.py` 实现 `Answerer` 协议，并在 `reader/strategies/_registry.py` 注册，命令行 `--strategy <name>` 即可启用。
