# OpenAI 兼容接口协议类型、模型配置模型与请求异常。
from dataclasses import dataclass, field
from typing import Any, Literal, TypeAlias, TypedDict


Provider: TypeAlias = Literal["openai"]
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
    """模型请求失败（网络超时、HTTP 错误、无效工具调用或本地工具执行底层故障）时抛出（HTTP 层映射为 502）。"""


class PublicSettings(TypedDict):
    """暴露给浏览器前端的安全设置视图（绝不含 API Key 明文）。"""

    provider: Provider
    base_url: str  # OpenAI 兼容服务根地址（不含末尾斜杠）
    has_api_key: bool  # 本地 .env 中是否已配置非空 API Key
    model: str  # 调用的模型 ID


@dataclass(frozen=True)
class Settings:
    """服务端内部使用的完整模型配置（含明文 api_key）。"""

    base_url: str = "https://api.openai.com/v1"  # 模型服务 Base URL（远程强制 HTTPS，本机回环允许 HTTP）
    api_key: str = field(default="", repr=False)
    model: str = ""  # 模型名称 ID
    provider: Provider = "openai"
    public_only: bool = False  # 用户自定义端点必须直接连接公网 HTTPS 服务。

    def public(self) -> PublicSettings:
        # 浏览器需要知道有没有配置 Key，实际密钥只由服务端在发模型请求时使用。
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "has_api_key": bool(self.api_key),
            "model": self.model,
        }
