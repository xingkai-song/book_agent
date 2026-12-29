import { useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from "react";
import { api, askBook, bookPath, ProgressChangedError } from "../../shared/api/client";
import { parseAnswer } from "../../shared/api/answer";
import { errorMessage } from "../../shared/feedback";
import { filterConversationForProgress } from "../../shared/progress";
import type { BookContents, BookStatus, Task } from "../../shared/types/reader";
import type { useSettings } from "../settings/useSettings";
import { conversationReducer, emptySession, type Session } from "./conversationReducer";

type Item = { id: string; title: string };
type History = { turns: Task[]; book: BookStatus };
type Menu = { items: Item[]; book: BookStatus };
const phases: Record<string, string> = {
  queued: "正在排队…", retrieving: "正在查找证据…", generating: "正在生成回答…",
};
function answer(row: Task) {
  return { ...parseAnswer(row.result, row.boundary), question: row.question, id: row.id };
}

export function useConversation(book: BookContents | null, applyStatus: (status: BookStatus) => void,
  settings: ReturnType<typeof useSettings>) {
  const [sessions, dispatch] = useReducer(conversationReducer, new Map<string, Session>());
  const [items, setItems] = useState<Item[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [phase, setPhase] = useState("");
  const [reload, refresh] = useReducer(n => n + 1, 0);
  const preferences = useRef(new Map<string, string>());
  const sequence = useRef(0);
  const latest = useRef(book);
  const submitting = useRef(false);
  const previousBook = useRef<BookContents | null>(null);
  const bookId = book?.id;
  const revision = book?.progress_revision;
  const session = (book && sessions.get(book.id)) || emptySession;
  const previous = session.conversation;
  const conversation = useMemo(
    () => book ? filterConversationForProgress(previous, book) : previous, [book, previous],
  );
  useLayoutEffect(() => {
    latest.current = book;
    if (book && conversation !== previous) {
      dispatch({ type: "trim", bookId: book.id, previous, safe: conversation });
    }
  }, [book, previous, conversation]);

  // 每次切书或进度变更均重新确认服务端可见历史，包括回退后又前进到原位置的情况。
  useLayoutEffect(() => {
    const ticket = ++sequence.current;
    submitting.current = false;
    setItems([]);
    setSelected(null);
    if (!bookId) return;
    const id = bookId;
    const old = previousBook.current;
    const next = latest.current;
    previousBook.current = next;
    const rewound = old?.id === id && next && (next.progress_chapter < old.progress_chapter ||
      (next.progress_chapter === old.progress_chapter && next.progress_offset < old.progress_offset));
    setLoading(true);
    async function load() {
      const menu = await api<Menu>(bookPath(id) + "/conversations");
      if (ticket !== sequence.current) return;
      if (menu.book.progress_revision !== revision) { applyStatus(menu.book); return; }
      setItems(menu.items);
      const target = preferences.current.get(id) ?? menu.items[0]?.id;
      const chosen = menu.items.find(i => i.id === target);
      const data = chosen ? await api<History>("/api/conversations/" + chosen.id) : null;
      if (ticket !== sequence.current) return;
      if (data && data.book.progress_revision !== revision) { applyStatus(data.book); return; }
      setSelected(chosen?.id ?? null);
      const rows = data?.turns ?? [];
      const last = rows.at(-1);
      const pending = last && phases[last.state] ? { ...last, original: last.question } : null;
      const notice = last?.error ? { note: last.error, error: true } :
        rewound ? { note: "已读位置已回退，超出范围的回答已隐藏。" } : null;
      const value = { ...emptySession, pending, conversation: {
        turns: rows.filter(t => t.state === "completed").map(answer), notice,
      } };
      setPhase(last ? phases[last.state] : "");
      dispatch({ type: "hydrate", bookId: id, value });
      setLoading(false);
    }
    void load().catch(e => {
      if (sequence.current !== ticket) return;
      dispatch({ type: "hydrate", bookId: id, value: { ...emptySession,
        conversation: { turns: [], notice: { note: errorMessage(e), error: true } } } });
      setLoading(false);
    });
    return () => { sequence.current++; };
  }, [bookId, revision, reload, applyStatus]);

  const taskId = session.pending?.id;
  useEffect(() => {
    if (!taskId || !bookId || loading || submitting.current) return;
    const ticket = sequence.current;
    let timer: number;
    let stopped = false;
    const poll = async () => {
      try {
        const row = await api<Task & { book: BookStatus }>("/api/questions/" + taskId);
        if (stopped || sequence.current !== ticket) return;
        if (row.book.progress_revision !== latest.current?.progress_revision) {
          applyStatus(row.book);
          return;
        }
        if (phases[row.state]) {
          setPhase(phases[row.state]);
          timer = window.setTimeout(poll, 1100);
        } else if (row.state === "completed") {
          dispatch({ type: "answer", bookId, turn: answer(row) });
        } else {
          dispatch({ type: "failure", bookId, id: taskId, message: row.error || "回答失败。" });
        }
      } catch (e) {
        if (stopped || sequence.current !== ticket) return;
        if (e instanceof TypeError) {
          setPhase("连接中断，正在恢复…");
          timer = window.setTimeout(poll, 3000);
        } else dispatch({ type: "failure", bookId, id: taskId, message: errorMessage(e) });
      }
    };
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [taskId, bookId, applyStatus, loading]);

  async function submit() {
    const question = session.draft.trim();
    if (!book || loading || !question || session.pending || submitting.current || book.index_state !== "ready") return;
    if (!settings.usable || !settings.choice) { settings.open(); return; }
    const ticket = sequence.current;
    const id = crypto.randomUUID();
    const bookId = book.id;
    submitting.current = true;
    setPhase("正在提交…");
    dispatch({ type: "start", bookId, id, original: session.draft });
    try {
      const task = await askBook(bookId, { question, ...settings.choice, request_id: id,
        conversation_id: selected, progress_revision: book.progress_revision });
      if (ticket !== sequence.current) return;
      submitting.current = false;
      preferences.current.set(bookId, task.conversation_id);
      setSelected(task.conversation_id);
      if (!selected) setItems(old => [{ id: task.conversation_id, title: question.slice(0, 40) }, ...old]);
      setPhase(phases[task.state] ?? "正在读取回答…");
      dispatch({ type: "hydrate", bookId, value: { ...session, draft: "", conversation,
        pending: { id: task.id, question, original: session.draft } } });
    } catch (e) {
      if (ticket !== sequence.current) return;
      submitting.current = false;
      if (e instanceof ProgressChangedError) applyStatus(e.book);
      dispatch({ type: "failure", bookId, id, message: errorMessage(e) });
    }
  }
  function select(id: string) {
    if (!bookId || session.pending) return;
    preferences.current.set(bookId, id);
    dispatch({ type: "reset", bookId });
    refresh();
  }
  const label = settings.label;
  return { ...session, conversation: loading ? emptySession.conversation : conversation,
    pending: loading ? null : session.pending, submit, phase, loading, items, selected, select,
    openSettings: settings.open, label,
    setDraft(value: string) { if (book) dispatch({ type: "draft", bookId: book.id, value }); },
    reset() { select(""); },
  };
}
