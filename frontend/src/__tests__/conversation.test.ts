import { expect, it } from "vitest";
import { conversationReducer, type Session } from "../features/conversation/conversationReducer";
import type { AnswerTurn } from "../shared/types/reader";

function turn(id: string): AnswerTurn {
  return {
    id, question: "问题" + id, answer: "无依据", evidence: [], missing_evidence: true,
    boundary: { chapter: 0, offset: 0 },
    retrieval: { calls: [], model_requests: 0, call_count: 0, budgets: {} },
  };
}

it("settles concurrent requests in reverse order and restores only the failed book's draft", () => {
  let state = new Map<string, Session>();
  state = conversationReducer(state, { type: "start", bookId: "A", id: "1", original: "  甲书  " });
  state = conversationReducer(state, { type: "start", bookId: "B", id: "2", original: "乙书" });
  state = conversationReducer(state, { type: "answer", bookId: "B", turn: turn("2") });
  expect(state.get("A")?.pending?.id).toBe("1");
  state = conversationReducer(state, { type: "failure", bookId: "A", id: "1", message: "请重试" });
  expect(state.get("A")?.draft).toBe("  甲书  ");
  expect(state.get("B")?.conversation.turns).toEqual([turn("2")]);
  expect(state.get("B")?.draft).toBe("");
  expect(state.get("B")?.conversation.notice).toBeNull();
});

it("ignores stale settlements and resets only the selected session", () => {
  let state = new Map<string, Session>();
  state = conversationReducer(state, { type: "draft", bookId: "B", value: "草稿" });
  state = conversationReducer(state, { type: "start", bookId: "A", id: "new", original: "新问题" });
  expect(conversationReducer(state, { type: "answer", bookId: "A", turn: turn("old") })).toBe(state);
  expect(conversationReducer(state, { type: "reset", bookId: "A" })).toBe(state);
  state = conversationReducer(state, { type: "answer", bookId: "A", turn: turn("new") });
  state = conversationReducer(state, { type: "reset", bookId: "A" });
  expect(state.has("A")).toBe(false);
  expect(state.get("B")?.draft).toBe("草稿");
});
