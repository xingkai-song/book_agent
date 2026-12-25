import { describe, expect, it } from "vitest";
import type { Evidence } from "../shared/types/reader";
import {
  citationNumbers,
  formatToolCallSummary,
  parseAnswerSegments,
} from "../features/conversation/citations";

function makeEvidence(number: number, chapter = 0): Evidence {
  return {
    number,
    block: number,
    chapter,
    start: 0,
    end: 10,
    text: `原文 ${number}`,
    sources: ["retrieved"],
  };
}

describe("citationNumbers", () => {
  it("expands single, comma-separated, Chinese comma, and range citations", () => {
    expect(citationNumbers("[1]")).toEqual([1]);
    expect(citationNumbers("[1,2,2]")).toEqual([1, 2]);
    expect(citationNumbers("[1，3]")).toEqual([1, 3]);
    expect(citationNumbers("[5-8, 10]")).toEqual([5, 6, 7, 8, 10]);
    expect(citationNumbers("[2–4]")).toEqual([2, 3, 4]);
  });

  it("rejects reversed, oversized, non-numeric, and overly long groups", () => {
    expect(citationNumbers("[3-1]")).toBeNull();
    expect(citationNumbers("[1-999999999]")).toBeNull();
    expect(citationNumbers("[1-51]")).toBeNull();
    expect(citationNumbers("[0]")).toBeNull();
    expect(citationNumbers("[abc]")).toBeNull();
    expect(citationNumbers(`[${"1,".repeat(101)}1]`)).toBeNull();
    expect(
      citationNumbers(`[${Array.from({ length: 51 }, (_, i) => i + 1).join(",")}]`),
    ).toBeNull();
  });
});

describe("parseAnswerSegments", () => {
  it("turns valid evidence numbers into clickable citations and leaves unknown/invalid text intact", () => {
    const passages = [1, 2, 3, 5, 6, 7, 8, 10, 11].map((n) => makeEvidence(n));
    const answer = "线索 [1,2,2] [1，3] [5-8, 10] [11,99] [3-1] [1-999999999]。";
    const segments = parseAnswerSegments(answer, passages);
    const citations = segments
      .filter((seg) => seg.type === "citation")
      .map((seg) => seg.label);
    const text = segments.map((seg) => (seg.type === "citation" ? seg.label : seg.text)).join("");

    expect(citations).toEqual(["[1]", "[2]", "[1]", "[3]", "[5]", "[6]", "[7]", "[8]", "[10]", "[11]"]);
    expect(text).toContain("[99] [3-1] [1-999999999]");
  });
});

describe("formatToolCallSummary", () => {
  it("formats read_recent and hybrid search calls", () => {
    expect(
      formatToolCallSummary({
        tool: "read_recent",
        arguments: { max_chars: 2000 },
        evidence: [1],
        details: { read_chars: 420, read_count: 2 },
      }),
    ).toBe("读取最近已读原文 · 420 字（2 块）");

    expect(
      formatToolCallSummary({
        tool: "search_hybrid",
        arguments: { query: "灯塔", keywords: ["求救", "暗号"], top_k: 6 },
        evidence: [2],
        details: {},
      }),
    ).toBe("混合检索 · 求救、暗号 · 灯塔 · Top 6");
  });
});
