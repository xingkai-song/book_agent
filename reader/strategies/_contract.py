# 策略模块对外契约：Answerer 接口、多轮历史类型与防剧透过滤、标准问答结果及共用边界校验。
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from typing import Literal, Protocol, TypeAlias, TypedDict, cast

from reader.library import BookStatus, IndexUnavailable, Position, Store
from reader.llm import ModelRequestError
from reader.tools import Evidence, RetrievalTrace, ToolSession


# 已注册的可选伴读策略标识："base"（固定调用最近原文 + 混合检索单轮直出的 baseline）
StrategyName: TypeAlias = Literal["base"]
MAX_HISTORY_TURNS: int = 6


class ReadingBoundary(TypedDict):
    """本次问答锁定使用的已读位置快照，随答案返回给前端核对防剧透边界。"""

    chapter: int  # 章节编号（0-based）
    offset: int  # 章内字符边界偏移（0-based Unicode 偏移）


class ConversationTurn(TypedDict):
    """多轮伴读追问中保存的单轮问答记录（不含完整原文，仅保留问题、回答与提问时的已读边界）。"""

    question: str  # 读者该轮提出的问题
    answer: str  # 模型该轮生成的回答
    boundary: ReadingBoundary  # 该轮回答所依赖的已读边界


class Answerer(Protocol):
    """HTTP 层唯一依赖的问答策略契约（Layer 3）：任意策略实现 ask(book_id, question, history) 即可接入 ReaderServer。"""

    def ask(
        self,
        book_id: str,
        question: str,
        history: Sequence[ConversationTurn] = (),
    ) -> Mapping[str, object]: ...


class ReadingResult(TypedDict):
    """伴读问答成功时返回给浏览器前端的标准 JSON 响应结构。"""

    answer: str  # 模型生成的自然语言答案（含 [1] 样式引用标记；无任何证据时返回统一提示语）
    evidence: list[Evidence]  # 本次问答收集并去重编号的全部「问答证据」（含坐标与原文）
    retrieval: RetrievalTrace  # 本次问答的工具调用过程与「检索详情」
    missing_evidence: bool  # 是否未能取得任何已读证据（True 时表示当前已读范围不足）
    boundary: ReadingBoundary  # 本轮问答开始时锁定的已读边界坐标


class ReadingErrorPayload(TypedDict):
    """模型或检索在问答中途失败时（HTTP 502）附带返回的局部证据与诊断轨迹。"""

    error: str  # 面向读者的错误提示语
    evidence: list[Evidence]  # 截至最后一次成功向模型发请求前已经送入上下文的证据快照
    retrieval: RetrievalTrace  # 截至失败点为止已发生的工具调用轨迹（含失败那一步记录）


class ReadingAnswerError(ModelRequestError):
    """策略执行期间底层模型/检索失败时抛出，携带已发生证据快照与调用轨迹（HTTP 层映射为 502）。"""

    def __init__(self, message: str, evidence: list[Evidence], retrieval: RetrievalTrace) -> None:
        super().__init__(message)
        self.payload: ReadingErrorPayload = {"error": message, "evidence": evidence, "retrieval": retrieval}


def filter_safe_history(
    history: Sequence[ConversationTurn],
    boundary: Position,
    *,
    limit: int = MAX_HISTORY_TURNS,
) -> list[ConversationTurn]:
    # 沿对话顺序保留未越过当前已读边界的轮次；一旦某轮越界即在安全边界处截断，并只取最近 limit 轮。
    if limit <= 0:
        return []
    safe: list[ConversationTurn] = []
    for turn in history:
        turn_boundary: ReadingBoundary = turn["boundary"]
        if Position(turn_boundary["chapter"], turn_boundary["offset"]) > boundary:
            break
        safe.append(turn)
    return safe[-limit:]


def prepare_reading(store: Store, book_id: str) -> Position:
    # 确认整书索引就绪，并读取本轮问答固定的已读边界。
    book: BookStatus = store.book(book_id)
    if book["index_state"] == "outdated":
        raise IndexUnavailable("索引需要更新，请在书架重新上传同一份 EPUB。")
    if book["index_state"] != "ready":
        message: str = "向量索引建立失败，请先重试。" if book["index_state"] == "failed" else "正在建立索引"
        raise IndexUnavailable(message)
    return Position(book["progress_chapter"], book["progress_offset"])


def finalize_result(
    answer: str,
    session: ToolSession,
    model_requests: int,
    boundary: Position,
) -> ReadingResult:
    # 把 [n] 对应的原文、阅读边界和检索详情组装给前端。无证据时返回统一提示。
    evidence: list[Evidence] = list(session.evidence.values())
    return {
        "answer": answer if evidence else "当前已读范围内未找到依据",
        "evidence": evidence,
        "retrieval": session.trace(model_requests),
        "missing_evidence": not evidence,
        "boundary": cast(ReadingBoundary, asdict(boundary)),
    }
