import { useEffect, useRef, useState, type Dispatch } from "react";
import { api, askBook, isTransient, ProgressChangedError } from "../../shared/api/client";
import { parseTurn } from "../../shared/api/answer";
import { errorMessage } from "../../shared/feedback";
import type { BookContents, BookStatus, Task } from "../../shared/types/reader";
import type { useSettings } from "../settings/useSettings";
import type { Session, Action } from "./conversationReducer";
import { phases, type useConversationHistory } from "./useConversationHistory";

export function useQuestionTask(book: BookContents | null, session: Session, dispatch: Dispatch<Action>,
  applyStatus: (book: BookStatus) => void, settings: ReturnType<typeof useSettings>,
  history: ReturnType<typeof useConversationHistory>) {
  const [phase, setPhase] = useState("");
  const sending = useRef<number | null>(null);
  const unconfirmed = useRef(new Map<string, { body: string; id: string }>());
  const { selected, loading, sequence } = history;
  const taskId = session.pending?.submitting ? null : session.pending?.id;
  const bookId = book?.id;
  const revision = book?.progress_revision;

  useEffect(() => {
    if (!taskId || !bookId || loading) return;
    const ticket = sequence.current;
    let timer: number;
    let stopped = false;
    const poll = async () => {
      try {
        const row = await api<Task & { book: BookStatus }>("/api/questions/" + taskId + "?compact=1");
        if (stopped || sequence.current !== ticket) return;
        if (row.id !== taskId || row.book.id !== bookId) throw new Error("问答任务不匹配。");
        if (row.book.progress_revision !== revision) {
          applyStatus(row.book);
          timer = window.setTimeout(poll, 1100);
          return;
        }
        const next = phases[row.state];
        if (next) {
          setPhase(next);
          timer = window.setTimeout(poll, 1100);
        } else if (row.state === "completed") {
          dispatch({ type: "answer", bookId, turn: parseTurn(row) });
        } else {
          dispatch({ type: "failure", bookId, id: taskId, message: row.error || "回答失败。" });
        }
      } catch (e) {
        if (stopped || sequence.current !== ticket) return;
        if (isTransient(e)) {
          setPhase("连接中断，正在恢复…");
          timer = window.setTimeout(poll, 3000);
        } else dispatch({ type: "failure", bookId, id: taskId, message: errorMessage(e) });
      }
    };
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [taskId, bookId, revision, applyStatus, loading, sequence, dispatch]);

  async function submit() {
    const question = session.draft.trim();
    const ticket = sequence.current;
    if (!book || loading || !question || session.pending || sending.current === ticket || book.index_state !== "ready") return;
    if (!settings.usable || !settings.choice) { settings.open(); return; }
    const bookId = book.id;
    const data = { question, ...settings.choice, conversation_id: selected, progress_revision: book.progress_revision };
    const body = JSON.stringify(data);
    const previous = unconfirmed.current.get(bookId);
    const id = previous?.body === body ? previous.id : crypto.randomUUID();
    unconfirmed.current.set(bookId, { body, id });
    sending.current = ticket;
    setPhase("正在提交…");
    dispatch({ type: "start", bookId, id, original: session.draft });
    try {
      const task = await askBook(bookId, { ...data, request_id: id });
      if (ticket !== sequence.current) return;
      unconfirmed.current.delete(bookId);
      history.accepted(task, question);
      setPhase(phases[task.state] ?? "正在读取回答…");
      dispatch({ type: "accepted", bookId, requestId: id, taskId: task.id });
    } catch (e) {
      if (ticket !== sequence.current) return;
      const unknown = isTransient(e);
      if (!unknown) unconfirmed.current.delete(bookId);
      if (e instanceof ProgressChangedError) applyStatus(e.book);
      dispatch({ type: "failure", bookId, id,
        message: unknown ? "提交结果尚未确认，原样重试会沿用本次请求编号。" : errorMessage(e) });
    } finally {
      if (sending.current === ticket) sending.current = null;
    }
  }

  function select(id: string) {
    if (!bookId || session.pending) return;
    unconfirmed.current.delete(bookId);
    history.select(id);
  }
  return { phase, submit, select };
}
