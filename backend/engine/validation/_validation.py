"""问答任务发布前校验已读边界、证据与检索详情。"""
import json

from backend.engine.domain import Block, Position
from backend.engine.ports import ModelRequestError, ReadStore
from backend.engine.strategies import ReadingResult
from backend.engine.tools import validate_candidates


def _count(value: object) -> bool:
    return type(value) is int and value >= 0


def validate_payload(
    store: ReadStore, book_id: str, boundary: Position,
    result: ReadingResult,
) -> None:
    try:
        if not isinstance(result, dict) or "error" in result:
            raise ValueError
        position = result["boundary"]
        if (
            not _count(position["chapter"]) or not _count(position["offset"])
            or Position(position["chapter"], position["offset"]) != boundary
            or not isinstance(result["answer"], str) or not result["answer"].strip()
            or type(result["missing_evidence"]) is not bool
            or result["missing_evidence"] == bool(result["evidence"])
        ):
            raise ValueError
        evidence = result["evidence"]
        if not isinstance(evidence, list):
            raise ValueError
        blocks: list[Block] = []
        for number, item in enumerate(evidence, 1):
            if (
                type(item["number"]) is not int or item["number"] != number
                or type(item["block"]) is not int
                or not isinstance(item["sources"], list) or not item["sources"]
                or any(source not in ("recent", "retrieved") for source in item["sources"])
            ):
                raise ValueError
            blocks.append(Block(item["block"] - 1, item["chapter"], item["start"], item["end"], item["text"]))
        store.validate_read_blocks(book_id, boundary, blocks)

        trace = result["retrieval"]
        if (
            not isinstance(trace["calls"], list)
            or not _count(trace["call_count"]) or trace["call_count"] != len(trace["calls"])
            or not _count(trace["model_requests"]) or not isinstance(trace["budgets"], dict)
            or any(not _count(b["used"]) or not _count(b["limit"]) for b in trace["budgets"].values())
        ):
            raise ValueError
        for call in trace["calls"]:
            if (
                not isinstance(call["tool"], str) or not isinstance(call["arguments"], dict)
                or not isinstance(call.get("error", ""), str) or not isinstance(call["evidence"], list)
                or any(type(n) is not int or n < 1 or n > len(evidence) for n in call["evidence"])
            ):
                raise ValueError
            validate_candidates(call["details"], boundary)
        json.dumps(result, allow_nan=False)
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError) as error:
        raise ModelRequestError("伴读策略返回的数据格式或已读范围无效。") from error
