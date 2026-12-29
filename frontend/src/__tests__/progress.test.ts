import { describe, expect, it } from "vitest";
import type { AnswerTurn, BookConversation } from "../shared/types/reader";
import { filterConversationForProgress, formatReadPosition, outside } from "../shared/progress";

function makeTurn(
  id: string,
  chapter: number,
  offset: number,
  evidenceEnd: number,
  candidateEnds: number[] = [],
): AnswerTurn {
  return {
    id,
    question: `Q-${id}`,
    answer: `A-${id}`,
    boundary: { chapter, offset },
    missing_evidence: false,
    evidence: [
      {
        number: 1,
        block: 1,
        chapter,
        start: 0,
        end: evidenceEnd,
        text: "text",
        sources: ["retrieved"],
      },
    ],
    retrieval: {
      calls: [
        {
          tool: "search_hybrid",
          arguments: { query: "q" },
          evidence: [1],
          details: {
            vector: candidateEnds.map((end, idx) => ({
              block: idx + 1,
              chapter,
              start: 0,
              end,
              rank: idx + 1,
              score: 0.9 - idx * 0.1,
            })),
          },
        },
      ],
      model_requests: 1,
      call_count: 1,
      budgets: {},
    },
  };
}

describe("outside", () => {
  it("treats passages ending exactly at the boundary as readable", () => {
    const book = { progress_chapter: 2, progress_offset: 10 };
    expect(outside({ chapter: 1, end: 999 }, book)).toBe(false);
    expect(outside({ chapter: 2, end: 10 }, book)).toBe(false);
    expect(outside({ chapter: 2, end: 11 }, book)).toBe(true);
    expect(outside({ chapter: 3, end: 0 }, book)).toBe(true);
  });
});

describe("filterConversationForProgress", () => {
  it("returns original conversation reference when all turns and candidates stay inside progress", () => {
    const conv: BookConversation = {
      turns: [makeTurn("t1", 0, 5, 5, [4, 5])],
      notice: null,
    };
    expect(filterConversationForProgress(conv, { progress_chapter: 1, progress_offset: 0 })).toBe(
      conv,
    );
  });

  it("truncates from first unsafe turn and uses distinct rewind message for index 0 vs later", () => {
    const t1 = makeTurn("t1", 0, 5, 5, [5, 12]);
    const t2 = makeTurn("t2", 1, 10, 10, [8]);
    const conv: BookConversation = { turns: [t1, t2], notice: null };

    const partial = filterConversationForProgress(conv, {
      progress_chapter: 0,
      progress_offset: 8,
    });
    expect(partial.turns).toHaveLength(1);
    expect(partial.turns[0].id).toBe("t1");
    expect(partial.turns[0].retrieval?.calls[0].details.vector).toHaveLength(1);
    expect(partial.notice).toEqual({ note: "已读位置已回退，超出当前进度的对话已清除。" });

    const total = filterConversationForProgress(conv, {
      progress_chapter: 0,
      progress_offset: 2,
    });
    expect(total.turns).toHaveLength(0);
    expect(total.notice).toEqual({ note: "已读位置已回退。请按当前进度重新提问。" });
  });
});

describe("formatReadPosition", () => {
  it("formats marking, empty, and saved reading positions", () => {
    expect(formatReadPosition({ progress_chapter: 0, progress_offset: 0 }, true)).toBe(
      "点击正文中刚读完的字符后方",
    );
    expect(formatReadPosition({ progress_chapter: 0, progress_offset: 0 }, false)).toBe(
      "尚未标记已读位置",
    );
    expect(formatReadPosition({ progress_chapter: 2, progress_offset: 7 }, false)).toBe(
      "已读至第 3 节 · 第 7 字",
    );
  });
});
