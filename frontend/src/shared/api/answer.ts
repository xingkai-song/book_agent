import { SEARCH_ROUTES } from "../types/reader";
import type { AnswerSummary, AnswerTurn, AskResponse, Task, ReadingPosition, ToolRecord, TracePassage } from "../types/reader";

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function integer(value: unknown, min = 0): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min;
}

function passage(item: unknown, limit: ReadingPosition): item is TracePassage {
  return record(item) && integer(item.block, 1) && integer(item.chapter) &&
    integer(item.start) && integer(item.end, item.start + 1) &&
    (item.chapter < limit.chapter || (item.chapter === limit.chapter && item.end <= limit.offset));
}

function validCall(call: unknown, limit: ReadingPosition, count: number): call is ToolRecord {
  if (!record(call) || typeof call.tool !== "string" || !record(call.arguments) ||
      !Array.isArray(call.evidence) || !call.evidence.every(n => integer(n, 1) && n <= count) ||
      !record(call.details) || (call.error !== undefined && typeof call.error !== "string")) return false;
  const details = call.details;
  return SEARCH_ROUTES.every(([key]) => {
    const items = details[key];
    return items === undefined || (Array.isArray(items) && items.every(item =>
      passage(item, limit) && integer(item.rank, 1) && Number.isFinite(item.score)));
  });
}

function validSummary(data: unknown, limit: ReadingPosition): data is AnswerSummary {
  if (!limit || !integer(limit.chapter) || !integer(limit.offset) || !record(data) || typeof data.answer !== "string" || !data.answer.trim() ||
      !record(data.boundary) || data.boundary.chapter !== limit.chapter || data.boundary.offset !== limit.offset ||
      !Array.isArray(data.evidence) || data.missing_evidence !== (data.evidence.length === 0)) return false;
  const evidence = data.evidence;
  if (!evidence.every((item, index) => record(item) && item.number === index + 1 &&
      typeof item.text === "string" && Array.isArray(item.sources) && item.sources.length > 0 &&
      item.sources.every(source => source === "recent" || source === "retrieved") &&
      passage(item, limit) && Array.from(item.text).length === item.end - item.start)) return false;
  return true;
}

function validAnswer(data: unknown, limit: ReadingPosition): data is AskResponse {
  if (!validSummary(data, limit) || !("retrieval" in data)) return false;
  const trace = data.retrieval;
  if (!record(trace) || !Array.isArray(trace.calls) || trace.call_count !== trace.calls.length ||
      !integer(trace.model_requests) || !record(trace.budgets) ||
      !Object.values(trace.budgets).every(b => record(b) && integer(b.used) && integer(b.limit)) ||
      !trace.calls.every(call => validCall(call, limit, data.evidence.length))) return false;
  return true;
}

/** 即使服务返回 200，也要先核对本轮边界和嵌套结构，再让结果进入会话。 */
export function parseAnswer(data: unknown, limit: ReadingPosition): AskResponse {
  if (!validAnswer(data, limit)) throw new Error("回答格式或已读范围无效，请重试。");
  return data;
}

export function parseTurn(row: Task): AnswerTurn {
  const data = row.result;
  if (!validSummary(data, row.boundary)) throw new Error("回答格式或已读范围无效，请重试。");
  const retrieval = "retrieval" in data ? parseAnswer(data, row.boundary).retrieval : null;
  return { ...data, retrieval, question: row.question, id: row.id };
}
