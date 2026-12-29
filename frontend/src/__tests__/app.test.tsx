import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "../app/App";
import * as paragraphs from "../features/reader/paragraphs";
import { parseAnswer } from "../shared/api/answer";
import type { AskResponse, BookContents } from "../shared/types/reader";

const book: BookContents = {
  id: "a".repeat(32), title: "灯塔", author: "", has_cover: 0, chapter_count: 1,
  chapters: [{ number: 0, title: "渡口", group_title: "", length: 1499 }],
  progress_chapter: 0, progress_offset: 2, progress_revision: 1,
  index_state: "ready", indexed: 1, total: 1, index_error: null, index_version: 2,
};
const answer: AskResponse = {
  answer: "看见灯塔 [1]", boundary: { chapter: 0, offset: 2 }, missing_evidence: false,
  evidence: [{ block: 1, number: 1, chapter: 0, start: 0, end: 2, text: "灯塔", sources: ["recent"] }],
  retrieval: { call_count: 0, model_requests: 1, calls: [], budgets: {} },
};

let reply: () => Promise<Response>;
let status: BookContents;

beforeEach(() => {
  status = book;
  reply = async () => Response.json(answer);
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path === "/api/models") return Response.json([{ id: 1, provider_name: "A", name: "chat" }]);
    if (path === "/api/me/keys") return Response.json([]);
    if (path.endsWith("/conversations")) return Response.json({ book: status, items: [] });
    if (path.endsWith("/questions")) return Response.json({ id: "task", conversation_id: "session", state: "queued" });
    if (path === "/api/questions/task?compact=1") {
      const result = await (await reply()).json();
      return Response.json({ id: "task", conversation_id: "session", question: "哪里？", state: "completed",
        book, boundary: answer.boundary, result });
    }
    if (path.endsWith("/status")) return Response.json(status);
    if (path.endsWith("/chapters/0")) return Response.json({
      ...book.chapters[0],
      paragraphs: Array.from({ length: 300 }, (_, i) => ({ start: i * 5, end: i * 5 + 4, text: "灯塔渡口" })),
    });
    return Response.json(path === "/api/books" ? [book] : status);
  }));
  Object.defineProperty(HTMLElement.prototype, "scrollTo", { configurable: true, value: vi.fn() });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(HTMLElement.prototype, "scrollTo");
});

async function open() {
  render(<App account={{ id: 1, username: "reader" }} logout={vi.fn()} error="" />);
  fireEvent.click(await screen.findByRole("button", { name: /灯塔/ }));
  await screen.findByRole("heading", { name: "渡口" });
  const input = screen.getByRole("textbox") as HTMLTextAreaElement;
  await waitFor(() => expect(input.disabled).toBe(false));
  return input;
}

it("typing a question does not recompute 300 unchanged paragraphs", async () => {
  const plan = vi.spyOn(paragraphs, "buildParagraphSegments");
  const input = await open();
  expect(plan).toHaveBeenCalledTimes(300);
  plan.mockClear();
  fireEvent.change(input, { target: { value: "灯" } });
  fireEvent.change(input, { target: { value: "灯塔" } });
  expect(input.value).toBe("灯塔");
  expect(plan).not.toHaveBeenCalled();
});

it("a malformed successful response restores the original draft and permits retry", async () => {
  reply = async () => Response.json({ answer: "缺少边界" });
  const input = await open();
  fireEvent.change(input, { target: { value: "  哪里？ " } });
  fireEvent.click(screen.getByRole("button", { name: "提问" }));
  await screen.findByText(/回答格式或已读范围无效/);
  expect(input.value).toBe("  哪里？ ");
  expect(input.disabled).toBe(false);
  reply = async () => Response.json(answer);
  fireEvent.click(screen.getByRole("button", { name: "提问" }));
  await screen.findByText(/看见灯塔/);
});

it("discards a delayed answer after a cross-tab rewind, even if progress later advances", async () => {
  let resolve!: (response: Response) => void;
  reply = () => new Promise(done => { resolve = done; });
  const input = await open();
  fireEvent.change(input, { target: { value: "看见了什么" } });
  fireEvent.click(screen.getByRole("button", { name: "提问" }));
  await waitFor(() => expect(resolve).toBeDefined());
  status = { ...book, progress_revision: 2, progress_offset: 1 };
  fireEvent.focus(window);
  await screen.findByText(/第 1 字$/);
  await act(async () => resolve(Response.json(answer)));
  await waitFor(() => expect(input.disabled).toBe(false));
  expect(screen.queryByText(/看见灯塔/)).toBeNull();
  status = { ...book, progress_revision: 3 };
  fireEvent.focus(window);
  await waitFor(() => expect(screen.getByText(/第 2 字$/)).toBeTruthy());
  expect(screen.queryByText(/看见灯塔/)).toBeNull();
});

it("validates evidence, trace and the exact requested boundary before rendering", () => {
  expect(parseAnswer(answer, answer.boundary)).toBe(answer);
  for (const invalid of [
    { ...answer, evidence: [null] },
    { ...answer, evidence: [{ ...answer.evidence[0], end: 3, text: "灯塔外" }] },
    { ...answer, boundary: { chapter: 1, offset: 0 } },
    { ...answer, retrieval: { ...answer.retrieval, call_count: 1, calls: [{}] } },
  ]) {
    expect(() => parseAnswer(invalid, answer.boundary)).toThrow(/格式或已读范围/);
  }
});

it("reuses the first request id after a lost response and sends no browser history", async () => {
  const original = fetch;
  const bodies: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    if (url.endsWith("/questions")) {
      bodies.push(String(init.body));
      if (bodies.length === 1) throw new TypeError("response lost");
    }
    return original(url, init);
  }));
  const input = await open();
  fireEvent.change(input, { target: { value: "哪里？" } });
  fireEvent.click(screen.getByRole("button", { name: "提问" }));
  await screen.findByText(/看见灯塔/);
  expect(bodies).toHaveLength(2);
  expect(bodies[0]).toEqual(bodies[1]);
  const body = JSON.parse(bodies[0]);
  expect(body.request_id).toBeTruthy();
  expect(body.history).toBeUndefined();
  expect(body.progress_revision).toBe(1);
});

it("keeps the same request after automatic retries fail, including a gateway error", async () => {
  const original = fetch;
  const bodies: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    if (url.endsWith("/questions")) {
      bodies.push(String(init.body));
      if (bodies.length === 1) return new Response("", { status: 502 });
      if (bodies.length === 2) throw new TypeError("offline");
    }
    return original(url, init);
  }));
  const input = await open();
  fireEvent.change(input, { target: { value: "哪里？" } });
  fireEvent.click(screen.getByRole("button", { name: "提问" }));
  await screen.findByText(/提交结果尚未确认/);
  expect(input.value).toBe("哪里？");
  fireEvent.click(screen.getByRole("button", { name: "提问" }));
  await screen.findByText(/看见灯塔/);
  expect(bodies).toHaveLength(3);
  expect(new Set(bodies).size).toBe(1);
});

it("prepends older turns and fetches the verified trace only when expanded", async () => {
  const original = fetch;
  let details = 0;
  const compact = { ...answer, retrieval: undefined };
  const task = { id: "new", question: "第二问", state: "completed", boundary: answer.boundary, result: compact };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    if (url.endsWith("/conversations")) return Response.json({ book, items: [{ id: "c", title: "第一问" }] });
    if (url === "/api/conversations/c?compact=1") return Response.json({ book, before: "new", turns: [task] });
    if (url === "/api/conversations/c?compact=1&before=new") {
      return Response.json({ book, before: null, turns: [{ ...task, id: "old", question: "第一问" }] });
    }
    if (url === "/api/questions/new") {
      details++;
      return Response.json({ ...task, book, result: answer });
    }
    return original(url, init);
  }));
  await open();
  await screen.findByText("第二问");
  fireEvent.click(screen.getByRole("button", { name: "加载更早的对话" }));
  await waitFor(() => expect(document.querySelectorAll(".ask-turn")).toHaveLength(2));
  expect(document.querySelector(".answer-question")?.textContent).toBe("第一问");
  expect(screen.queryByText("加载更早的对话")).toBeNull();
  expect(details).toBe(0);
  fireEvent.click(screen.getAllByText("检索详情")[1]);
  await screen.findByText("检索详情 · 工具调用 0 次");
  expect(details).toBe(1);
});

it("keeps history on consecutive forward progress but refetches after a skipped revision", async () => {
  const menuCount = () => vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith("/conversations")).length;
  await open();
  expect(menuCount()).toBe(1);
  status = { ...book, progress_revision: 2, progress_offset: 3 };
  fireEvent.focus(window);
  await screen.findByText(/第 3 字$/);
  expect(menuCount()).toBe(1);
  status = { ...book, progress_revision: 4, progress_offset: 5 };
  fireEvent.focus(window);
  await waitFor(() => expect(menuCount()).toBe(2));
});
