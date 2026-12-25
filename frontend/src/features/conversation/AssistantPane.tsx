import type { BookContents, PassageLocation } from "../../shared/types/reader";
import { IndexStatus } from "../../shared/components/IndexStatus";
import { ConversationTurnCard } from "./ConversationTurnCard";
import { QuestionInput } from "./QuestionInput";
import { useAnswerScroll } from "./useAnswerScroll";
import type { useConversation } from "./useConversation";

interface AssistantPaneProps {
  open: boolean;
  book: BookContents;
  chat: ReturnType<typeof useConversation>;
  savingPosition: boolean;
  questionRef: React.RefObject<HTMLTextAreaElement | null>;
  onSubmit: () => void;
  onClose: (instant: boolean) => void;
  onRetryIndex: (bookId: string) => void;
  onJumpTo: (passage: PassageLocation) => void;
}

export function AssistantPane({
  open, book, chat, savingPosition, questionRef, onSubmit, onClose, onRetryIndex, onJumpTo,
}: AssistantPaneProps) {
  const { pending, revealTurnId, conversation: { turns, notice } } = chat;
  const { panel, rememberScroll } = useAnswerScroll(pending);
  const waiting = pending !== null;
  const hasConversation = turns.length > 0 || !!notice;

  return (
    <aside
      id="assistant"
      className={`assistant pane${open ? " is-open" : ""}`}
      aria-label="伴读问答"
      inert={!open}
    >
      <div className="pane-heading">
        <h2>伴读问答</h2>
        <div className="pane-actions">
          <button
            className="button quiet"
            id="ask-reset"
            type="button"
            hidden={!hasConversation}
            disabled={waiting}
            onClick={() => { chat.reset(); questionRef.current?.focus(); }}
          >
            新对话
          </button>
          <button
            className="button quiet"
            id="ask-close"
            type="button"
            onClick={(event) => onClose(event.detail === 0)}
          >
            收起
          </button>
        </div>
      </div>
      <div id="index-status" className="index-status">
        <IndexStatus book={book} onRetry={onRetryIndex} />
      </div>
      <div ref={panel} onScroll={rememberScroll} id="ask-result" className="ask-result" aria-live="polite">
        {turns.map((turn) => (
          <ConversationTurnCard
            key={turn.id}
            turn={turn}
            reveal={turn.id === revealTurnId}
            onJumpTo={onJumpTo}
          />
        ))}
        {pending ? (
          <>
            <p className="ask-bubble answer-question">{pending.question}</p>
            <p className="ask-bubble ask-note">正在查找证据并生成回答…</p>
          </>
        ) : notice ? (
          <p className={notice.error ? "ask-bubble ask-note ask-error" : "ask-bubble ask-note"}>
            {notice.note}
          </p>
        ) : turns.length === 0 ? (
          <p className="ask-bubble ask-note">
            标记已读位置后，你可以提问、连续追问，查看模型用到的原文，再跳回书中核对。
          </p>
        ) : null}
      </div>
      <QuestionInput book={book} waiting={waiting} savingPosition={savingPosition}
        draft={chat.draft} onDraftChange={chat.setDraft} questionRef={questionRef} onSubmit={onSubmit} />
    </aside>
  );
}
