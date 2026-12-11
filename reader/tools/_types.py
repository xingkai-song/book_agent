# 伴读工具对外数据类型与参数校验异常。
from collections.abc import Mapping
from typing import Literal, NotRequired, TypeAlias, TypedDict

from reader.retrieval import SearchDetails


# 问答证据的取得途径："recent"（最近已读原文）或 "retrieved"（检索召回）
EvidenceSource: TypeAlias = Literal["recent", "retrieved"]
ToolArguments: TypeAlias = dict[str, object]  # 工具执行回调接收的已解析 JSON 参数字典
ToolDetails: TypeAlias = SearchDetails | Mapping[str, object]  # 单次工具执行附带的诊断详情（如各路检索排名或 read_count）


class Evidence(TypedDict):
    """单条「问答证据」：记录送入模型的原文片段、引用编号、书内定位坐标与来源集合。"""

    number: int  # 本次问答内唯一引用编号（1-based，对应答案中的 [1]、[2]）
    block: int  # 全书检索块展示编号（1-based，由 Block.id + 1 转换而来）
    chapter: int  # 所属章节编号（0-based，供前端精确跳章定位）
    title: str  # 所属章节标题
    start: int  # 原文起点在所属章节内的字符偏移（含，[start, end)）
    end: int  # 原文终点在所属章节内的字符偏移（不含；若为当前章被截断的最近块，则为已读 offset）
    text: str  # 实际交给模型的已读原文片段
    sources: list[EvidenceSource]  # 命中该片段的来源列表（同一片段被多路命中时合并去重，如 ["recent", "retrieved"]）


class ModelPassage(TypedDict):
    """精简后的原文片段视图：在工具结果或首轮上下文中直接发送给大模型阅读。"""

    number: int  # 引用编号（1-based，与 Evidence.number 一致，模型用 [n] 引用）
    chapter: int  # 章节展示编号（注意：已转为 1-based，便于模型按人类习惯理解「第几节」）
    title: str  # 章节标题
    text: str  # 原文正文（不包含内部定位偏移 start/end）


class ToolSuccess(TypedDict):
    """工具调用成功时，序列化为 role="tool" 消息返回给大模型的结构。"""

    passages: list[ModelPassage]  # 本次工具命中的带编号原文片段（已按上限截断并去重编号）
    remaining_calls: int  # 该工具所属预算桶在本次问答中剩余的可用次数


class ToolError(TypedDict):
    """工具参数不合法或超出预算时，返回给大模型的错误提示（不中断问答，允许模型自行纠偏）。"""

    error: str  # 中文错误原因说明


class ToolRecord(TypedDict):
    """单次工具调用的审计记录，收进 RetrievalTrace 返回前端「检索详情」展示。"""

    tool: str  # 模型调用的工具名称（如 "read_recent"、"search_keywords"）
    arguments: ToolArguments  # 解码且可标准 JSON 序列化的入参字典（非法/含 Infinity 时兜底为 {}）
    evidence: list[int]  # 本次调用入选并送入模型的问答证据引用编号（对应 Evidence.number）列表
    details: ToolDetails  # 各路召回排名详情或读取块数等元信息
    error: NotRequired[str]  # 若本次调用失败或超额，记录错误信息；成功时不出现该键


class BudgetUsage(TypedDict):
    """单个工具预算桶在一次问答中的消耗统计。"""

    used: int  # 实际尝试调用次数（合法调用与无效参数调用均计入）
    limit: int  # 该预算桶本次问答允许的最大调用次数


class RetrievalTrace(TypedDict):
    """一次伴读问答的完整「检索详情」轨迹。"""

    calls: list[ToolRecord]  # 工具调用的顺序记录（含直接调用与模型调用，以及失败和超额尝试）
    model_requests: int  # 本次问答实际向大模型接口发起的请求总轮数
    call_count: int  # 本次问答工具调用总项数（等于 len(calls)）
    budgets: dict[str, BudgetUsage]  # 各预算桶（如 "recent"、"search" 及自定义桶）的使用量与上限


class InvalidToolArguments(ValueError):
    """工具入参类型或取值范围不合法时抛出；由 ToolSession 转为 ToolError 返还给模型。"""
