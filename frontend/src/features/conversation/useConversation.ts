import { useLayoutEffect, useMemo, useReducer } from "react";
import { filterConversationForProgress } from "../../shared/progress";
import type { BookContents, BookStatus } from "../../shared/types/reader";
import type { useSettings } from "../settings/useSettings";
import { conversationReducer, emptySession, type Session } from "./conversationReducer";
import { useConversationHistory } from "./useConversationHistory";
import { useQuestionTask } from "./useQuestionTask";

export function useConversation(book: BookContents | null, applyStatus: (status: BookStatus) => void,
  settings: ReturnType<typeof useSettings>) {
  const [sessions, dispatch] = useReducer(conversationReducer, new Map<string, Session>());
  const session = (book && sessions.get(book.id)) || emptySession;
  const previous = session.conversation;
  const conversation = useMemo(
    () => book ? filterConversationForProgress(previous, book) : previous, [book, previous],
  );
  useLayoutEffect(() => {
    if (book && conversation !== previous) {
      dispatch({ type: "trim", bookId: book.id, previous, safe: conversation });
    }
  }, [book, previous, conversation]);

  const history = useConversationHistory(book, applyStatus, dispatch);
  const { loading, selected, items, before, paging, pageError, loadOlder } = history;
  const task = useQuestionTask(book, session, dispatch, applyStatus, settings, history);
  return { ...session, ...task, conversation: loading ? emptySession.conversation : conversation,
    pending: loading ? null : session.pending, loading, selected, items, before, paging, pageError, loadOlder,
    openSettings: settings.open, label: settings.label, applyStatus,
    setDraft(value: string) { if (book) dispatch({ type: "draft", bookId: book.id, value }); },
    reset() { task.select(""); },
  };
}
