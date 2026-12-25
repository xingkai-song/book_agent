"""问答用例入口。模型调用方式、提示词与工具选择仍由各策略决定。"""
from ._reading import ProgressChanged, ReadingService

__all__ = ["ProgressChanged", "ReadingService"]
