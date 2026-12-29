"""与文件格式和存储无关的阅读坐标、检索块和索引版本。"""
from ._types import Block, Position

CURRENT_INDEX_VERSION = 2

__all__ = ["Block", "Position", "CURRENT_INDEX_VERSION"]
