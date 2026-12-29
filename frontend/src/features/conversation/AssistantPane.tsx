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
        <button className="button quiet model-choice" onClick={chat.openSettings}>{chat.label}</button>
        {chat.items.length > 0 && <select className="history-select" aria-label="切换对话"
          disabled={waiting} value={chat.selected ?? ""} onChange={e => chat.select(e.target.value)}>
          <option value="">新对话</option>
          {chat.items.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select>}
      </div>
      <div ref={panel} onScroll={rememberScroll} id="ask-result" className="ask-result" aria-live="polite">
        {chat.before && <button className="button quiet" type="button" onClick={chat.loadOlder}
          disabled={chat.paging}>{chat.paging ? "正在加载…" : "加载更早的对话"}</button>}
        {chat.pageError && <p className="ask-bubble ask-note ask-error">{chat.pageError}</p>}
        {turns.map((turn) => (
          <ConversationTurnCard
            key={turn.id}
            turn={turn}
            applyStatus={chat.applyStatus}
            reveal={turn.id === revealTurnId}
            onJumpTo={onJumpTo}
          />
        ))}
        {pending ? (
          <>
            <p className="ask-bubble answer-question">{pending.question}</p>
            <p className="ask-bubble ask-note">{chat.phase}</p>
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
      <QuestionInput book={book} waiting={waiting || chat.loading} savingPosition={savingPosition}
        draft={chat.draft} onDraftChange={chat.setDraft} questionRef={questionRef} onSubmit={onSubmit} />
    </aside>
  );
}
