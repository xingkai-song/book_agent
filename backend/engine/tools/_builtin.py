# [Layer 2 · 伴读工具模块 · 内部实现] 重建后的 4 个可插拔伴读工具（最近已读原文、关键词搜索、向量检索、混合检索）与参数校验器。
from backend.engine.domain import Block
from backend.engine.retrieval import SearchResult, retrieve, retrieve_keywords, retrieve_vectors

from ._context import ReadingContext
from ._registry import Tool
from ._types import InvalidToolArguments, ToolArguments


DEFAULT_RECENT_CHARS: int = 2000
MIN_RECENT_CHARS: int = 200
MAX_RECENT_CHARS: int = 8000
DEFAULT_TOP_K: int = 6
MAX_TOP_K: int = 12
MAX_QUERY_LENGTH: int = 600
MAX_KEYWORDS: int = 12

QUERY_PARAM: dict[str, object] = {
    "type": "string",
    "minLength": 1,
    "maxLength": MAX_QUERY_LENGTH,
    "description": "要查找的事件、人物关系、语义改写或原文线索",
}
KEYWORDS_PARAM: dict[str, object] = {
    "type": "array",
    "minItems": 1,
    "maxItems": MAX_KEYWORDS,
    "items": {"type": "string", "minLength": 1},
    "description": "从问题和已有线索中选出的完整人名、地名、称谓或原话短语",
}


def _top_k_param(default: int, maximum: int) -> dict[str, object]:
    return {
        "type": "integer",
        "minimum": 1,
        "maximum": maximum,
        "description": f"最多返回的原文片段数（1 到 {maximum}，默认 {default}）",
    }


def query_arg(args: ToolArguments) -> str:
    value: object = args.get("query")
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= MAX_QUERY_LENGTH:
        raise InvalidToolArguments("query 应为非空搜索词。")
    return value.strip()


def keywords_arg(args: ToolArguments) -> list[str]:
    # 每项保留为一个完整字符串，检索器将按完整短语做连续子串匹配。
    values: object = args.get("keywords")
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= MAX_KEYWORDS
        or not all(isinstance(word, str) and word.strip() for word in values)
        or sum(len(word) for word in values) > MAX_QUERY_LENGTH
    ):
        raise InvalidToolArguments("keywords 应为非空关键词列表。")
    return [word.strip() for word in values]


def optional_keywords_arg(args: ToolArguments) -> list[str] | None:
    if "keywords" not in args or args["keywords"] is None:
        return None
    return keywords_arg(args)


def recent_chars_arg(
    args: ToolArguments,
    *,
    default: int = DEFAULT_RECENT_CHARS,
    maximum: int = MAX_RECENT_CHARS,
) -> int:
    if "max_chars" not in args or args["max_chars"] is None:
        return default
    value: object = args["max_chars"]
    if type(value) is not int or not MIN_RECENT_CHARS <= value <= maximum:
        raise InvalidToolArguments(f"max_chars 应为 {MIN_RECENT_CHARS} 到 {maximum} 之间的整数。")
    return value


def top_k_arg(
    args: ToolArguments,
    *,
    default: int = DEFAULT_TOP_K,
    maximum: int = MAX_TOP_K,
) -> int:
    if "top_k" not in args or args["top_k"] is None:
        return default
    value: object = args["top_k"]
    if type(value) is not int or not 1 <= value <= maximum:
        raise InvalidToolArguments(f"top_k 应为 1 到 {maximum} 之间的整数。")
    return value


def make_read_recent_tool(
    *,
    default_chars: int = DEFAULT_RECENT_CHARS,
    max_chars: int = MAX_RECENT_CHARS,
) -> Tool:
    def _run(args: ToolArguments, ctx: ReadingContext) -> tuple[list[Block], dict[str, int]]:
        limit: int = recent_chars_arg(args, default=default_chars, maximum=max_chars)
        selected: list[Block] = ctx.recent_blocks(limit)
        return selected, {
            "read_count": len(selected),
            "read_chars": sum(len(block.text) for block in selected),
            "max_chars": limit,
        }

    return Tool(
        name="read_recent",
        description="按字符数从已读位置向前读取最近的连续已读原文（包含边界所在的未读完片段），适合衔接刚读到的剧情、人称指代和局部细节。",
        parameters={
            "max_chars": {
                "type": "integer",
                "minimum": MIN_RECENT_CHARS,
                "maximum": max_chars,
                "description": f"目标读取字符数（{MIN_RECENT_CHARS} 到 {max_chars}，默认 {default_chars}）",
            },
        },
        budget="recent",
        execute=_run,
        source="recent",
        required=(),
    )


def make_keyword_search_tool(
    *,
    default_top_k: int = DEFAULT_TOP_K,
    max_top_k: int = MAX_TOP_K,
) -> Tool:
    def _run(args: ToolArguments, ctx: ReadingContext) -> SearchResult:
        keywords: list[str] = keywords_arg(args)
        top_k: int = top_k_arg(args, default=default_top_k, maximum=max_top_k)
        return retrieve_keywords(keywords, ctx.read_blocks(include_vectors=False), top_k=top_k)

    return Tool(
        name="search_keywords",
        description="按完整人名、地名、称谓或原话短语在已读原文中精确检索，不做重排，适合人物回溯与原话核对。",
        parameters={
            "keywords": KEYWORDS_PARAM,
            "top_k": _top_k_param(default_top_k, max_top_k),
        },
        budget="search",
        execute=_run,
        required=("keywords",),
    )


def make_vector_search_tool(
    *,
    default_top_k: int = DEFAULT_TOP_K,
    max_top_k: int = MAX_TOP_K,
) -> Tool:
    def _run(args: ToolArguments, ctx: ReadingContext) -> SearchResult:
        query: str = query_arg(args)
        top_k: int = top_k_arg(args, default=default_top_k, maximum=max_top_k)
        return retrieve_vectors(query, ctx.read_blocks(include_vectors=True), ctx.runtime, top_k=top_k)

    return Tool(
        name="search_vectors",
        description="按语义相似度在已读原文中检索，不做重排，适合措辞不同、隐喻或抽象情节的跨章回忆。",
        parameters={
            "query": QUERY_PARAM,
            "top_k": _top_k_param(default_top_k, max_top_k),
        },
        budget="search",
        execute=_run,
        required=("query",),
    )


def make_hybrid_search_tool(
    *,
    default_top_k: int = DEFAULT_TOP_K,
    max_top_k: int = MAX_TOP_K,
) -> Tool:
    def _run(args: ToolArguments, ctx: ReadingContext) -> SearchResult:
        query: str = query_arg(args)
        keywords: list[str] | None = optional_keywords_arg(args)
        top_k: int = top_k_arg(args, default=default_top_k, maximum=max_top_k)
        return retrieve(query, ctx.read_blocks(include_vectors=True), ctx.runtime, keywords=keywords, top_k=top_k)

    return Tool(
        name="search_hybrid",
        description="结合词法（可选完整关键词或自动分词 BM25）与语义向量双路召回，再经 RRF 融合与重排返回高相关已读原文。",
        parameters={
            "query": QUERY_PARAM,
            "keywords": KEYWORDS_PARAM,
            "top_k": _top_k_param(default_top_k, max_top_k),
        },
        budget="search",
        execute=_run,
        required=("query",),
    )
