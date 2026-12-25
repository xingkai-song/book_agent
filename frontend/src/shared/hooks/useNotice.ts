import { useCallback, useEffect, useRef, useState } from "react";
import type { FeedbackMessage } from "../types/reader";

const EMPTY_NOTICE: FeedbackMessage = { message: "", error: false };

export function useNotice(durationMs = 3200): {
  notice: FeedbackMessage;
  notify: (message: string, error?: boolean) => void;
} {
  const [notice, setNotice] = useState<FeedbackMessage>(EMPTY_NOTICE);
  const timerRef = useRef<number | undefined>(undefined);

  const notify = useCallback(
    (message: string, error = false) => {
      setNotice({ message, error });
      window.clearTimeout(timerRef.current);
      if (message) {
        timerRef.current = window.setTimeout(() => {
          setNotice(EMPTY_NOTICE);
        }, durationMs);
      }
    },
    [durationMs],
  );

  useEffect(() => () => window.clearTimeout(timerRef.current), []);

  return { notice, notify };
}
