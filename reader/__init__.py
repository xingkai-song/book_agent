# 书伴（book_agent）核心包。采用严格单向分层的模块化单体架构，各业务模块位于 reader.* 子包中：
#   - Composition Root: reader/server.py（总装入口，仅依赖 Layer 1~5 对外接口）
#   - Layer 5 接入层:   reader/web/（HTTP 服务与浏览器前端，不直接依赖 tools）
#   - Layer 4 应用层:   reader/application/（锁定已读位置、过滤会话、校验策略结果）
#   - Layer 3 策略层:   reader/strategies/（独立策略文件，各自拥有编排循环、Prompt 与工具组合）
#   - Layer 2 工具层:   reader/tools/（可插拔伴读工具抽象、会话与上下文）
#   - Layer 1 基础层:   reader/retrieval/（依赖 library）、reader/llm/（无内部包依赖）、reader/library/（无内部包依赖）
# 模块边界规则：各子包根目录 __init__.py（__all__）为唯一对外接口，_* 开头文件为私有实现，禁止跨包直接导入。
