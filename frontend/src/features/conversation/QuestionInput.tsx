import { useRef } from "react";
import type { BookContents } from "../../shared/types/reader";

interface QuestionInputProps {
  book: BookContents;
  waiting: boolean;
  savingPosition: boolean;
  draft: string;
  questionRef: React.RefObject<HTMLTextAreaElement | null>;
  onDraftChange: (value: string) => void;
  onSubmit: () => void;
}

export function QuestionInput({
  book, waiting, savingPosition, draft, questionRef, onDraftChange, onSubmit,
}: QuestionInputProps) {
  const formRef = useRef<HTMLFormElement | null>(null);
  const submitButtonRef = useRef<HTMLButtonElement | null>(null);

  const ready = book.index_state === "ready";
  const submitDisabled = !ready || waiting || savingPosition;

  const hintText = waiting
    ? "当前问答结束后可修改已读位置"
    : ready
      ? "基于已读原文 · 支持多轮追问"
      : book.index_state === "outdated"
        ? "请先在书架更新索引"
        : book.index_state === "failed"
          ? "请先重试建立索引"
          : "正在建立索引";

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onSubmit();
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) {
      return;
    }
    // 中文输入法确认候选词也可能产生 Enter。兼容用 229 报告组合输入的浏览器。
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
    event.preventDefault();
    const send = submitButtonRef.current;
    if (!event.repeat && send && !send.disabled) {
      formRef.current?.requestSubmit(send);
    }
  };

  return (
    <form ref={formRef} id="ask-form" className="ask-form" onSubmit={handleSubmit}>
      <label className="visually-hidden" htmlFor="question">
        提问
      </label>
      <span id="ask-keyboard-hint" className="visually-hidden">
        回车发送，Shift+Enter 换行。
      </span>
      <div className="ask-composer">
        <textarea
          ref={questionRef}
          id="question"
          placeholder="输入你想问的…"
          rows={2}
          maxLength={600}
          aria-describedby="ask-hint ask-keyboard-hint"
          disabled={!ready || waiting}
          value={draft}
          onChange={(event) => onDraftChange(event.target.value)}
          onKeyDown={handleKeyDown}
        />
        <button
          ref={submitButtonRef}
          id="ask-submit"
          className="button primary ask-send"
          type="submit"
          title="回车发送，Shift+Enter 换行"
          disabled={submitDisabled}
        >
          <span id="ask-submit-label">{waiting ? "回答中…" : "提问"}</span>
          <span className="ask-send-icon" aria-hidden="true" />
        </button>
      </div>
      <span id="ask-hint" className="muted">
        {hintText}
      </span>
    </form>
  );
}
