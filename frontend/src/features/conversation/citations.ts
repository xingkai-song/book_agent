import type { Evidence, ToolRecord } from "../../shared/types/reader";

export const TOOL_LABELS: Readonly<Record<string, string>> = {
  read_recent: "读取最近已读原文",
  search_keywords: "关键词检索",
  search_vectors: "向量检索",
  search_hybrid: "混合检索",
};

/** 限制展开量，避免模型意外生成的超长区间阻塞页面。 */
export function citationNumbers(group: string): number[] | null {
  if (group.length > 200) return null;
  const numbers = new Set<number>();
  for (const part of group.slice(1, -1).split(/[,，]/)) {
    const range = /^(\d+)(?:\s*[-–]\s*(\d+))?$/.exec(part.trim());
    if (!range) return null;
    const start = Number(range[1]);
    const end = Number(range[2] ?? range[1]);
    if (!Number.isSafeInteger(end) || start < 1 || start > end || end - start >= 50) return null;
    for (let i = start; i <= end; i += 1) numbers.add(i);
    if (numbers.size > 50) return null;
  }
  return [...numbers];
}

export type AnswerSegment =
  | { type: "text"; text: string }
  | { type: "citation"; label: string; passage: Evidence };

export function parseAnswerSegments(answer: string, passages: Evidence[]): AnswerSegment[] {
  const byNumber = new Map(passages.map((item) => [item.number, item]));
  const rawSegments = answer.split(/(\[[\d\s,，–-]+\])/g);
  const result: AnswerSegment[] = [];

  for (const [index, segment] of rawSegments.entries()) {
    if (!segment) continue;
    const numbers = index % 2 ? citationNumbers(segment) : null;
    if (!numbers || !numbers.some((n) => byNumber.has(n))) {
      result.push({ type: "text", text: segment });
      continue;
    }
    for (const n of numbers) {
      const passage = byNumber.get(n);
      const label = `[${n}]`;
      if (passage) {
        result.push({ type: "citation", label, passage });
      } else {
        result.push({ type: "text", text: label });
      }
    }
  }

  return result;
}

export function formatToolCallSummary(call: ToolRecord): string {
  const { keywords, query, max_chars, top_k } = call.arguments;
  const label = Object.hasOwn(TOOL_LABELS, call.tool) ? TOOL_LABELS[call.tool] : "工具调用";
  const parts: string[] = [label];

  if (call.tool === "read_recent") {
    if (typeof call.details.read_chars === "number" && typeof call.details.read_count === "number") {
      parts.push(`${call.details.read_chars} 字（${call.details.read_count} 块）`);
    } else if (typeof max_chars === "number") {
      parts.push(`${max_chars} 字`);
    }
  }
  if (Array.isArray(keywords)) {
    parts.push(keywords.filter((word): word is string => typeof word === "string").join("、"));
  }
  if (typeof query === "string") parts.push(query);
  if (typeof top_k === "number") parts.push(`Top ${top_k}`);

  return parts.join(" · ");
}
