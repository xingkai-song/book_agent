import { useLayoutEffect, useReducer, useRef, useState, type Dispatch } from "react";
import { api, bookPath } from "../../shared/api/client";
import { parseTurn } from "../../shared/api/answer";
import { errorMessage } from "../../shared/feedback";
import type { BookContents, BookStatus, Task } from "../../shared/types/reader";
import { emptySession, type Action } from "./conversationReducer";

type Item = { id: string; title: string };
type History = { turns: Task[]; before: string | null; book: BookStatus };
type Menu = { items: Item[]; book: BookStatus };

export const phases: Partial<Record<Task["state"], string>> = {
  queued: "正在排队…", retrieving: "正在查找证据…", generating: "正在生成回答…", staged: "正在保存回答…",
};

function page(id: string, before?: string) {
  const query = new URLSearchParams({ compact: "1" });
  if (before) query.set("before", before);
  return api<History>("/api/conversations/" + id + "?" + query);
}

export function useConversationHistory(book: BookContents | null, applyStatus: (book: BookStatus) => void,
  dispatch: Dispatch<Action>) {
  const [items, setItems] = useState<Item[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [before, setBefore] = useState<string | null>(null);
  const [paging, setPaging] = useState(false);
  const [pageError, setPageError] = useState("");
  const [reload, refresh] = useReducer(n => n + 1, 0);
  const preferences = useRef(new Map<string, string>());
  const sequence = useRef(0);
  const last = useRef<{ book: BookContents | null; reload: number } | null>(null);
  const loaded = useRef(false);
  const id = book?.id;
  const revision = book?.progress_revision;

  useLayoutEffect(() => () => { sequence.current++; }, []);
  useLayoutEffect(() => {
    const old = last.current;
    last.current = { book, reload };
    const previous = old?.book;
    // 连续前进不影响已有会话。版本跳跃可能包含先回退再前进，必须重新核对。
    const same = book && previous && previous.id === book.id;
    const rewound = same && (book.progress_chapter < previous.progress_chapter ||
      (book.progress_chapter === previous.progress_chapter && book.progress_offset < previous.progress_offset));
    if (loaded.current && same && old.reload === reload && !rewound &&
        book.progress_revision === previous.progress_revision + 1) return;
    const ticket = ++sequence.current;
    loaded.current = false;
    setItems([]);
    setSelected(null);
    setBefore(null);
    setPageError("");
    setPaging(false);
    setLoading(!!id);
    if (!id) return;
    const bookId = id;

    async function load() {
      const menu = await api<Menu>(bookPath(bookId) + "/conversations");
      if (ticket !== sequence.current) return;
      if (menu.book.progress_revision !== revision) { applyStatus(menu.book); return; }
      const preferred = preferences.current.get(bookId);
      const chosen = preferred === "" ? null : menu.items.find(i => i.id === preferred) ?? menu.items[0];
      const data = chosen ? await page(chosen.id) : null;
      if (ticket !== sequence.current) return;
      if (data && data.book.progress_revision !== revision) { applyStatus(data.book); return; }
      const rows = data?.turns ?? [];
      const tail = rows.at(-1);
      const pending = tail && phases[tail.state] ? { ...tail, original: tail.question } : null;
      const notice = tail?.error ? { note: tail.error, error: true } :
        rewound ? { note: "已读位置已回退，超出范围的回答已隐藏。" } : null;
      const turns = rows.filter(t => t.state === "completed").map(parseTurn);
      dispatch({ type: "hydrate", bookId, value: { ...emptySession, pending, conversation: { turns, notice } } });
      setBefore(data?.before ?? null);
      setItems(menu.items);
      setSelected(chosen?.id ?? null);
      loaded.current = true;
      setLoading(false);
    }
    void load().catch(e => {
      if (sequence.current !== ticket) return;
      dispatch({ type: "hydrate", bookId, value: { ...emptySession,
        conversation: { turns: [], notice: { note: errorMessage(e), error: true } } } });
      setLoading(false);
    });
  }, [id, revision, reload, applyStatus, dispatch]);

  async function loadOlder() {
    if (!id || paging || !selected || !before) return;
    const ticket = sequence.current;
    setPaging(true);
    setPageError("");
    try {
      const data = await page(selected, before);
      if (ticket !== sequence.current) return;
      if (data.book.progress_revision !== revision) { applyStatus(data.book); return; }
      dispatch({ type: "prepend", bookId: id, turns: data.turns.filter(t => t.state === "completed").map(parseTurn) });
      setBefore(data.before);
    } catch (e) {
      if (ticket === sequence.current) setPageError(errorMessage(e));
    } finally {
      if (ticket === sequence.current) setPaging(false);
    }
  }

  function select(target: string) {
    if (!id) return;
    preferences.current.set(id, target);
    dispatch({ type: "reset", bookId: id });
    refresh();
  }

  function accepted(task: Task, question: string) {
    if (!id) return;
    preferences.current.set(id, task.conversation_id);
    setSelected(task.conversation_id);
    if (!selected) setItems(old => [{ id: task.conversation_id, title: question.slice(0, 40) }, ...old]);
  }
  return { items, selected, loading, select, accepted, sequence, before, loadOlder, pageError, paging };
}
