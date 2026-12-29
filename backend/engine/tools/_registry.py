# [Layer 2 · 伴读工具模块 · 内部实现] 可插拔工具定义与工具执行会话。Tool 描述单个能力，ToolSession 同时支持策略直调与模型工具调用。
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import json
import math

from backend.engine.domain import Block, Position
from backend.engine.ports import ModelRequestError, ToolCall, ToolSchema

from ._context import ReadingContext
from ._types import (
    Evidence, EvidenceSource, InvalidToolArguments, ModelPassage, RetrievalTrace,
    ToolArguments, ToolDetails, ToolError, ToolRecord, ToolSuccess,
)


def validate_candidates(details: ToolDetails, boundary: Position) -> None:
    """检索详情里未入选的候选也能点击跳转，必须遵守同一个已读边界。"""
    if not isinstance(details, dict):
        raise ValueError("工具详情格式无效。")
    for route in ("keywords", "bm25", "vector", "reranked"):
        items = details.get(route, [])
        if not isinstance(items, list):
            raise ValueError("候选列表格式无效。")
        for item in items:
            if (
                not isinstance(item, dict)
                or any(type(item.get(k)) is not int for k in ("chapter", "start", "end", "block", "rank"))
                or item["chapter"] < 0 or not 0 <= item["start"] < item["end"]
                or item["block"] < 1 or item["rank"] < 1
                or Position(item["chapter"], item["end"]) > boundary
                or type(item.get("score")) not in (int, float) or not math.isfinite(item["score"])
            ):
                raise ValueError("检索候选超出已读范围或格式无效。")


def model_passages(passages: list[Evidence]) -> list[ModelPassage]:
    # 只发送引用编号、从 1 开始的章节序号和已读原文。完整章名可能包含未读内容。
    return [
        {"number": item["number"], "chapter": item["chapter"] + 1, "text": item["text"]}
        for item in passages
    ]


@dataclass(frozen=True)
class Tool:
    """可插拔伴读工具定义（Layer 2）：自包含工具描述、入参 Schema、所属预算桶与执行回调。"""

    name: str  # 暴露给大模型的工具名称（须唯一）
    description: str  # 向大模型解释何时及如何使用该工具
    parameters: dict[str, dict[str, object]]  # 工具入参的 JSON Schema properties 字典
    budget: str  # 该工具消耗的预算桶名称（如 "recent"、"search" 或策略自定义桶名）
    execute: Callable[[ToolArguments, ReadingContext], tuple[list[Block], ToolDetails]]  # 本地执行函数：(入参, 已读上下文) -> (选中块, 诊断详情)
    source: EvidenceSource = "retrieved"  # 产出片段在 Evidence.sources 中标记的来源类别
    required: tuple[str, ...] | None = None  # 必填入参字段名；为 None 时默认全部参数必填

    @property
    def required_fields(self) -> tuple[str, ...]:
        return tuple(self.parameters) if self.required is None else self.required

    def schema(self) -> ToolSchema:
        # 将本地工具包装为 Chat Completions 的 function tool 声明。执行回调留在本地。
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": self.parameters,
                    "required": list(self.required_fields),
                    "additionalProperties": False,
                },
            },
        }


class ToolSession:
    """单次伴读问答的工具运行会话（Layer 2）。

    同时支持：
    1. 确定性策略通过 `invoke(name, args)` 直接调用工具并沉淀证据与轨迹；
    2. Agent 策略通过 `available()` 与 `execute(tool_call)` 驱动模型工具调用循环。
    """

    def __init__(self, tools: Sequence[Tool], context: ReadingContext, *, budgets: Mapping[str, int]) -> None:
        self.tools: dict[str, Tool] = {tool.name: tool for tool in tools}  # 注册到本轮会话的工具映射：工具名 -> Tool 实例
        self.context: ReadingContext = context  # 绑定了书籍 ID 与已读边界的执行上下文
        self.limits: dict[str, int] = dict(budgets)  # 各预算桶的最大调用次数上限：桶名 -> 上限
        self.used: Counter[str] = Counter()  # 各预算桶已消耗的调用次数计数
        self.calls: list[ToolRecord] = []  # 按时间顺序记录的历次工具调用审计轨迹
        self.evidence: dict[tuple[int, int, int], Evidence] = {}  # 去重后的问答证据表：键为 (chapter, start, end)

    def available(self) -> list[ToolSchema]:
        # 下一轮只公开还有额度的工具，当前响应内并行列出的多项调用仍要逐条检查。
        return [
            tool.schema()
            for tool in self.tools.values()
            if self.used[tool.budget] < self.limits.get(tool.budget, 0)
        ]

    def add_passages(self, blocks: list[Block], source: EvidenceSource) -> list[Evidence]:
        self.context.store.validate_read_blocks(self.context.book_id, self.context.boundary, blocks)
        passages: list[Evidence] = []
        for block in blocks:
            # 相同章、起点、终点复用 [n]，同时留下各个来源。被截短的块按其实际终点编号。
            # number 是本次问答的引用号，block 是全书检索块编号，两者各自从 1 开始显示。
            key: tuple[int, int, int] = (block.chapter, block.start, block.end)
            if key not in self.evidence:
                self.evidence[key] = {
                    "number": len(self.evidence) + 1, "block": block.id + 1,
                    "chapter": block.chapter,
                    "start": block.start, "end": block.end, "text": block.text, "sources": [],
                }
            item: Evidence = self.evidence[key]
            if source not in item["sources"]:
                item["sources"].append(source)
            passages.append(item)
        return passages

    def evidence_snapshot(self) -> list[Evidence]:
        return [{**item, "sources": item["sources"].copy()} for item in self.evidence.values()]

    def invoke(self, name: str, args: ToolArguments | None = None) -> list[Evidence]:
        # 供确定性策略直接调用工具：沿用统一预算、校验、去重编号与轨迹记录，校验失败抛出 InvalidToolArguments。
        call_args: ToolArguments = dict(args) if args is not None else {}
        try:
            json.dumps(call_args, allow_nan=False, ensure_ascii=False).encode()
        except (ValueError, RecursionError, UnicodeEncodeError) as error:
            raise InvalidToolArguments("工具参数无法序列化为标准 JSON。") from error
        entry: ToolRecord = {"tool": name, "arguments": call_args, "evidence": [], "details": {}}
        self.calls.append(entry)
        selected, _remaining = self._invoke_core(entry, self.tools.get(name), call_args, valid_call_type=True)
        return selected

    def execute(self, call: ToolCall) -> ToolSuccess | ToolError:
        function: object = call.get("function")
        function = function if isinstance(function, dict) else {}
        name: object = function.get("name")
        name = name if isinstance(name, str) else ""
        raw: object = function.get("arguments")
        # 接口把 arguments 放在 JSON 字符串里。也验证解码结果能随调用记录发回浏览器。
        try:
            args: object = json.loads(raw) if isinstance(raw, str) else None
            if isinstance(args, dict):
                json.dumps(args, allow_nan=False, ensure_ascii=False).encode()
        except (ValueError, RecursionError, UnicodeEncodeError):
            args = None
        entry: ToolRecord = {"tool": name, "arguments": args if isinstance(args, dict) else {}, "evidence": [], "details": {}}
        # 调用尝试先写进轨迹，这样参数错误、超额或执行失败也能定位到具体的调用。
        self.calls.append(entry)
        try:
            selected, remaining = self._invoke_core(
                entry, self.tools.get(name), args, valid_call_type=call.get("type") == "function",
            )
        except InvalidToolArguments as error:
            return {"error": str(error)}
        return {"passages": model_passages(selected), "remaining_calls": remaining}

    def _invoke_core(
        self,
        entry: ToolRecord,
        tool: Tool | None,
        args: object,
        *,
        valid_call_type: bool,
    ) -> tuple[list[Evidence], int]:
        if tool is None or not valid_call_type:
            raise self._fail_invalid(entry, "请选择一个已提供的工具。")
        budget: str = tool.budget
        limit: int = self.limits.get(budget, 0)
        if self.used[budget] >= limit:
            raise self._fail_invalid(entry, "该工具的调用额度已用完。")
        # 已知工具在有额度时尝试一次就扣一次。参数无效也会消耗这次调用额度。
        self.used[budget] += 1
        allowed_keys: set[str] = set(tool.parameters.keys())
        required_keys: set[str] = set(tool.required_fields)
        if not isinstance(args, dict) or not (required_keys <= args.keys() <= allowed_keys):
            raise self._fail_invalid(entry, "工具参数与声明不符。")
        try:
            blocks: list[Block]
            details: ToolDetails
            blocks, details = tool.execute(args, self.context)
            validate_candidates(details, self.context.boundary)
            selected = self.add_passages(blocks, tool.source)
        except InvalidToolArguments as error:
            entry["error"] = str(error)
            raise
        except (RuntimeError, ValueError, OSError, TypeError, OverflowError) as error:
            # 参数错可作为工具消息让模型改正。运行时故障结束问答，并保留已记下的轨迹。
            message: str = "读取原文或检索失败。请检查本地运行环境。"
            entry["error"] = message
            raise ModelRequestError(message) from error
        # 本地轨迹保留候选排名，返回给策略或模型的工具结果只带选中的原文及剩余额度。
        entry.update(evidence=[item["number"] for item in selected], details=details)
        return selected, limit - self.used[budget]

    @staticmethod
    def _fail_invalid(entry: ToolRecord, message: str) -> InvalidToolArguments:
        entry["error"] = message
        return InvalidToolArguments(message)

    def trace(self, model_requests: int) -> RetrievalTrace:
        # 一次模型请求可以产生多个工具调用，也可以直接回答。两个计数分别记录。
        return {
            "calls": self.calls,
            "model_requests": model_requests,
            "call_count": len(self.calls),
            "budgets": {name: {"used": self.used[name], "limit": limit} for name, limit in self.limits.items()},
        }
