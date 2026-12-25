import { useLayoutEffect, useRef } from "react";
import type { PendingQuestion } from "../../shared/types/reader";

export function useAnswerScroll(pending: PendingQuestion | null) {
  const panel = useRef<HTMLDivElement>(null);
  const previous = useRef<{ top: number; atBottom: boolean } | null>(null);

  function rememberScroll() {
    const el = panel.current;
    if (pending && el) {
      previous.current = { top: el.scrollTop, atBottom: el.scrollHeight - el.clientHeight - el.scrollTop < 12 };
    }
  }

  useLayoutEffect(() => {
    const el = panel.current;
    if (!el) return;
    if (pending) {
      el.scrollTop = el.scrollHeight;
      previous.current = { top: el.scrollTop, atBottom: true };
      return;
    }
    const before = previous.current;
    previous.current = null;
    if (!before) return;
    const last = el.lastElementChild;
    if (!before.atBottom || !last) {
      el.scrollTop = before.top;
      return;
    }
    const answer = last.querySelector(".answer-copy");
    const anchor = answer && answer.getBoundingClientRect().top - last.getBoundingClientRect().top >
      el.clientHeight / 2 ? answer : last;
    el.scrollTop += anchor.getBoundingClientRect().top - el.getBoundingClientRect().top - 12;
  }, [pending]);

  return { panel, rememberScroll };
}
