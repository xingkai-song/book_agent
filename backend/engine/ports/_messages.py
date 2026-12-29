# OpenAI 兼容接口的消息、工具声明与请求异常。
from typing import Any, Literal, TypeAlias, TypedDict


ModelPayload: TypeAlias = dict[str, Any]  # 策略提供的请求字典（含 messages/tools/tool_choice 等）
ModelMessage: TypeAlias = dict[str, Any]  # 对话消息字典（含 role/content/tool_calls/reasoning_content 等）
ToolCall: TypeAlias = dict[str, Any]  # 模型返回的单个工具调用对象（含 id/type/function）


class ToolFunction(TypedDict):
    """OpenAI Function Calling 中 function 字段的描述结构。"""

    name: str  # 工具唯一标识符
    description: str  # 向模型说明该工具用途与使用时机
    parameters: dict[str, object]  # 工具入参的 JSON Schema 定义


class ToolSchema(TypedDict):
    """发给模型接口的完整工具声明包装结构。"""

    type: Literal["function"]  # 固定为 "function"
    function: ToolFunction  # 具体函数工具定义


class ModelRequestError(RuntimeError):
    """模型请求失败（网络超时、HTTP 错误、无效工具调用或本地工具执行底层故障）时抛出。"""
