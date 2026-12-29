# [Layer 1 · 检索与索引模块 · 内部实现] 已读正文的检索算法。调用方先从 ReadStore 取出符合边界的块，再传给这里排序。
# 每个入口都返回选中的正文块和各路候选的排名详情。
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator
from functools import lru_cache
import math
import re
from typing import TYPE_CHECKING, Literal, TypeAlias, TypedDict
import unicodedata

from backend.engine.domain import Block

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray
    from backend.engine.ports import RetrievalRuntime


class RankedCandidate(TypedDict):
    """单路检索（keywords / bm25 / vector / reranked）产出的候选块排名详情，随检索详情返回前端核对。"""

    block: int  # 全书检索块展示编号（1-based，由 Block.id + 1 转换而来）
    chapter: int  # 所属章节编号（0-based）
    start: int  # 块起点在所属章节中的字符偏移（含，[start, end)）
    end: int  # 块终点在所属章节中的字符偏移（不含）
    rank: int  # 在当前检索路线中的名次（1-based，从 1 开始）
    score: float  # 当前检索路线给出的相关性分数（各路线量纲独立）


RankedBlocks: TypeAlias = list[tuple[Block, float]]
SearchDetails: TypeAlias = dict[str, list[RankedCandidate]]
SearchResult: TypeAlias = tuple[list[Block], SearchDetails]


TOKENS: re.Pattern[str] = re.compile(r"[\u3400-\u9fff\U00020000-\U0002fa1f]+|[^\W_\u3400-\u9fff\U00020000-\U0002fa1f]+", re.UNICODE)


def terms(text: str) -> Iterator[str]:
    # 固定策略的 BM25 用这套分词。统一大小写与兼容字符后，汉字同时生成单字和相邻二字，
    # 例如「灯塔」会生成「灯」「塔」「灯塔」，连续的拉丁字母和数字则按整段保留。
    for match in TOKENS.finditer(unicodedata.normalize("NFKC", text).casefold()):
        word: str = match.group()
        if "\u3400" <= word[0] <= "\u9fff" or "\U00020000" <= word[0] <= "\U0002fa1f":
            yield from word
            yield from (word[i:i + 2] for i in range(len(word) - 1))
        else:
            yield word


TERM_CACHE_SIZE = 1024
VECTOR_PAGE_SIZE = 128
VECTOR_CACHE_PAGES = 32


@lru_cache(maxsize=TERM_CACHE_SIZE)
def _term_counts(text: str) -> Counter[str]:
    # 缓存只按正文内容命中。文档频率和平均长度仍基于本轮已读集合计算。
    return Counter(terms(text))


def _bm25(question: str, blocks: list[Block], *, limit: int = 20) -> RankedBlocks:
    query: set[str] = set(terms(question))
    docs: list[Counter[str]] = []
    lengths: list[int] = []
    for i, block in enumerate(blocks):
        # 顺序扫描长书时避免后半段逐个淘汰已缓存的前缀。临时结果只留本次命中的词。
        counts = _term_counts(block.text) if i < TERM_CACHE_SIZE else Counter(terms(block.text))
        lengths.append(counts.total())
        docs.append(Counter({term: counts[term] for term in counts.keys() & query}))
    return _lexical_rank(query, blocks, docs, lengths, limit=limit)


def _keyword_rank(keywords: list[str], blocks: list[Block], *, limit: int = 20) -> RankedBlocks:
    # 工具策略的关键词路径保留模型给出的完整短语。块内出现任意一项就可参与打分。
    # 这里的匹配单位是连续子串，人名「白石渡口」需要四字连续出现。
    query: set[str] = {unicodedata.normalize("NFKC", keyword).casefold() for keyword in keywords}
    texts: list[str] = [unicodedata.normalize("NFKC", block.text).casefold() for block in blocks]
    docs: list[Counter[str]] = [Counter({keyword: text.count(keyword) for keyword in query}) for text in texts]
    return _lexical_rank(query, blocks, docs, [len(text) for text in texts], limit=limit)


def _lexical_rank(
    query: set[str],
    blocks: list[Block],
    docs: list[Counter[str]],
    lengths: list[int],
    *,
    limit: int = 20,
) -> RankedBlocks:
    if not query or not docs:
        return []
    average: float = max(sum(lengths) / len(docs), 1)
    # BM25 的 IDF 权重来自当前候选集。出现于较少块的线索通常更能区分候选。
    document_counts: Counter[str] = Counter(term for doc in docs for term in doc.keys() & query if doc[term])
    weights: dict[str, float] = {
        term: math.log1p((len(docs) - count + 0.5) / (count + 0.5))
        for term, count in document_counts.items()
    }
    scored: RankedBlocks = []
    for block, doc, length in zip(blocks, docs, lengths):
        # 词频贡献随重复次数逐渐饱和，并按块长调整，减少长块仅凭字多获得的优势。
        length_weight: float = 1.5 * (0.25 + 0.75 * length / average)
        score: float = sum(
            weights[term] * (doc[term] * 2.5) / (doc[term] + length_weight)
            for term in sorted(doc.keys() & query) if doc[term]
        )
        if score > 0:
            scored.append((block, score))
    return sorted(scored, key=lambda item: (-item[1], item[0].id))[:limit]


def _matrix(page: tuple[bytes, ...]) -> NDArray[np.float32]:
    import numpy as np

    matrix = np.stack([np.frombuffer(vector, dtype="<f4") for vector in page])
    matrix.setflags(write=False)
    return matrix


_cached_matrix = lru_cache(maxsize=VECTOR_CACHE_PAGES)(_matrix)


def _vectors(question: str, blocks: list[Block], runtime: RetrievalRuntime, *, limit: int = 20) -> RankedBlocks:
    if not blocks:
        return []

    import numpy as np

    vectors: list[bytes] = []
    for block in blocks:
        vector: bytes | None = block.vector
        if vector is None:
            raise RuntimeError("向量索引未完整保存。")
        vectors.append(vector)
    # 分页复用已读向量。页键包含每一行的精确字节，截断前缀不会命中整块。
    query = runtime.embed([question])[0]
    scores = np.empty(len(vectors), dtype=np.float32)
    for start in range(0, len(vectors), VECTOR_PAGE_SIZE):
        page = tuple(vectors[start:start + VECTOR_PAGE_SIZE])
        matrix = _cached_matrix if start < VECTOR_PAGE_SIZE * VECTOR_CACHE_PAGES else _matrix
        scores[start:start + len(page)] = matrix(page) @ query
    ranked: NDArray[np.intp] = np.argsort(-scores, kind="stable")[:limit]
    return [(blocks[i], float(scores[i])) for i in ranked]


def _trace(block: Block, rank: int, score: float) -> RankedCandidate:
    # 候选详情里保留坐标、名次和分数，方便前端跳到书中核对。
    return {
        "block": block.id + 1, "chapter": block.chapter,
        "start": block.start, "end": block.end, "rank": rank, "score": score,
    }


def retrieve_keywords(keywords: list[str], blocks: list[Block], *, top_k: int = 6) -> SearchResult:
    recall_limit: int = max(20, top_k)
    ranked: RankedBlocks = _keyword_rank(keywords, blocks, limit=recall_limit)
    return _result(ranked, top_k=top_k, keywords=ranked)


def retrieve_vectors(
    query: str,
    blocks: list[Block],
    runtime: RetrievalRuntime,
    *,
    top_k: int = 6,
) -> SearchResult:
    recall_limit: int = max(20, top_k)
    ranked: RankedBlocks = _vectors(query, blocks, runtime, limit=recall_limit)
    return _result(ranked, top_k=top_k, vector=ranked)


def retrieve(
    question: str,
    complete_blocks: list[Block],
    runtime: RetrievalRuntime,
    *,
    keywords: list[str] | None = None,
    top_k: int = 6,
) -> SearchResult:
    # 两路各自召回最多 max(20, top_k) 块。词法路线按调用方式使用 BM25 分词或完整短语。
    recall_limit: int = max(20, top_k)
    if keywords is None:
        lexical: RankedBlocks = _bm25(question, complete_blocks, limit=recall_limit)
        route_name: Literal["bm25", "keywords"] = "bm25"
    else:
        lexical = _keyword_rank(keywords, complete_blocks, limit=recall_limit)
        route_name = "keywords"
    semantic: RankedBlocks = _vectors(question, complete_blocks, runtime, limit=recall_limit)
    fused_scores: defaultdict[int, float] = defaultdict(float)
    candidates: dict[int, Block] = {}
    # RRF（倒数排名融合）只看各路名次。落在两路高位的同一块会同时获得两份贡献。
    # 这样可以融合量纲不同的词法分数和向量相似度。
    for route in (lexical, semantic):
        for rank, (block, _) in enumerate(route, 1):
            candidates[block.id] = block
            fused_scores[block.id] += 1 / (60 + rank)
    fused_ids: list[int] = sorted(fused_scores, key=fused_scores.__getitem__, reverse=True)
    fused: list[Block] = [candidates[block_id] for block_id in fused_ids]
    # 只对合并后的候选做 BGE 重排。重排模型成对读取查询和原文，然后按新分数排序。
    scores: list[float] = runtime.rerank(question, [block.text for block in fused]) if fused else []
    ranked: RankedBlocks = sorted(zip(fused, scores), key=lambda item: -item[1])
    return _result(ranked, top_k=top_k, **{route_name: lexical, "vector": semantic, "reranked": ranked})


def _result(ranked: RankedBlocks, *, top_k: int = 6, **routes: RankedBlocks) -> SearchResult:
    # 最多 top_k 块进入工具结果。各路未入选的候选仍出现在检索详情中，以便追查为什么没选上。
    trace: SearchDetails = {
        key: [_trace(block, rank, score) for rank, (block, score) in enumerate(items, 1)]
        for key, items in routes.items()
    }
    return [block for block, _ in ranked[:top_k]], trace
