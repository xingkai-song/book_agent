import { useEffect } from "react";
import type { BookStatus } from "../types/reader";

export function indexing(book: BookStatus): boolean {
  return book.index_state === "queued" || book.index_state === "building";
}

export function useIndexPolling(active: boolean, refresh: () => Promise<void>) {
  useEffect(() => {
    if (!active) return;
    let stopped = false;
    async function poll() {
      try {
        await refresh();
      } catch {
        // 服务临时不可达时保留当前画面，下一轮继续。
      }
      if (!stopped) timer = window.setTimeout(poll, 1300);
    }
    let timer = window.setTimeout(poll, 1300);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [active, refresh]);
}
