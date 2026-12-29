import type { AnswerTurn, BookConversation, PendingQuestion } from "../../shared/types/reader";

export interface Session {
  conversation: BookConversation;
  pending: (PendingQuestion & { id: string; original: string; submitting?: boolean }) | null;
  draft: string;
  revealTurnId: string | null;
}

export const emptySession: Session = {
  conversation: { turns: [], notice: null },
  pending: null,
  draft: "",
  revealTurnId: null,
};

export type Action = { bookId: string } & (
  | { type: "hydrate"; value: Session }
  | { type: "prepend"; turns: AnswerTurn[] }
  | { type: "accepted"; requestId: string; taskId: string }
  | { type: "draft"; value: string }
  | { type: "start"; id: string; original: string }
  | { type: "answer"; turn: AnswerTurn }
  | { type: "failure"; id: string; message: string }
  | { type: "trim"; previous: BookConversation; safe: BookConversation }
  | { type: "reset" }
);

function update(session: Session, action: Action): Session {
  const { pending, conversation } = session;
  switch (action.type) {
    case "hydrate":
      return { ...action.value, draft: session.draft || action.value.draft };
    case "prepend":
      return { ...session, conversation: { ...conversation, turns: [...action.turns, ...conversation.turns] } };
    case "accepted":
      if (pending?.id !== action.requestId) return session;
      return { ...session, pending: { ...pending, submitting: false, id: action.taskId } };
    case "draft":
      return pending ? session : { ...session, draft: action.value };
    case "start":
      if (pending) return session;
      return {
        conversation: { ...conversation, notice: null },
        pending: { id: action.id, submitting: true, original: action.original, question: action.original.trim() },
        draft: "",
        revealTurnId: null,
      };
    case "answer":
      if (pending?.id !== action.turn.id) return session;
      return {
        ...emptySession, revealTurnId: action.turn.id,
        conversation: { turns: [...conversation.turns, action.turn], notice: null },
      };
    case "failure":
      if (pending?.id !== action.id) return session;
      return {
        ...emptySession, draft: pending.original,
        conversation: { ...conversation, notice: { note: action.message, error: true } },
      };
    case "trim":
      if (conversation !== action.previous) return session;
      return { ...session, conversation: action.safe, revealTurnId: null };
    case "reset":
      return pending ? session : emptySession;
  }
}

export function conversationReducer(state: Map<string, Session>, action: Action) {
  const before = state.get(action.bookId) ?? emptySession;
  const after = update(before, action);
  if (before === after) return state;
  const next = new Map(state);
  if (after === emptySession) next.delete(action.bookId);
  else next.set(action.bookId, after);
  return next;
}
