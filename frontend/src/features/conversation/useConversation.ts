import { useLayoutEffect, useMemo, useReducer, useRef } from "react";
import { askBook, ProgressChangedError } from "../../shared/api/client";
import { errorMessage } from "../../shared/feedback";
import { filterConversationForProgress } from "../../shared/progress";
import type { BookContents, BookStatus } from "../../shared/types/reader";
import { conversationReducer, emptySession, type Session } from "./conversationReducer";

export function useConversation(book: BookContents | null, applyStatus: (status: BookStatus) => void) {
  const [sessions, dispatch] = useReducer(conversationReducer, new Map<string, Session>());
  const sequence = useRef(0);
  const session = (book && sessions.get(book.id)) || emptySession;
  const previous = session.conversation;

  // 切回一本书、跨页回退、迟到的回答都要先按当前进度过滤，再展示或发送给模型。
  const conversation = useMemo(
    () => book ? filterConversationForProgress(previous, book) : previous, [book, previous],
  );
  useLayoutEffect(() => {
    if (book && conversation !== previous) {
      dispatch({ type: "trim", bookId: book.id, previous, safe: conversation });
    }
  }, [book, previous, conversation]);

  async function submit() {
    const question = session.draft.trim();
    if (!book || !question || session.pending || book.index_state !== "ready") return;
    const bookId = book.id;
    const id = "turn-" + ++sequence.current;
    dispatch({ type: "start", bookId, id, original: session.draft });
    try {
      const result = await askBook(bookId, {
        question,
        history: conversation.turns.slice(-6).map(({ question, answer, boundary }) => (
          { question, answer, boundary }
        )),
        boundary: { chapter: book.progress_chapter, offset: book.progress_offset },
      });
      dispatch({ type: "answer", bookId, turn: { ...result, question, id } });
    } catch (error) {
      if (error instanceof ProgressChangedError && error.book.id === bookId) applyStatus(error.book);
      dispatch({ type: "failure", bookId, id, message: errorMessage(error) });
    }
  }

  return {
    ...session, conversation, submit,
    setDraft(value: string) { if (book) dispatch({ type: "draft", bookId: book.id, value }); },
    reset() { if (book) dispatch({ type: "reset", bookId: book.id }); },
  };
}
