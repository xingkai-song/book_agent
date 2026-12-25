import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchBookContents, fetchBookStatus, markBookProgress, retryBookIndex,
} from "../../shared/api/client";
import { errorMessage, type Notify } from "../../shared/feedback";
import { indexing, useIndexPolling } from "../../shared/hooks/useIndexPolling";
import type { BookContents, BookStatus, ReadingPosition } from "../../shared/types/reader";

export function useReadingProgress(notify: Notify) {
  const [book, setBook] = useState<BookContents | null>(null);
  const [saving, setSaving] = useState<Set<string>>(() => new Set());
  const navigation = useRef(0);
  const channel = useRef<BroadcastChannel | null>(null);
  const bookId = book?.id;

  async function openBook(id: string) {
    const ticket = ++navigation.current;
    try {
      const loaded = await fetchBookContents(id);
      if (ticket === navigation.current) setBook(loaded);
    } catch (error) {
      if (ticket === navigation.current) notify(errorMessage(error), true);
    }
  }

  function goHome() {
    navigation.current++;
    setBook(null);
  }

  const applyStatus = useCallback((status: BookStatus) => {
    setBook(current => {
      if (!current || current.id !== status.id || current.progress_revision > status.progress_revision) {
        return current;
      }
      return { ...current, ...status };
    });
  }, []);

  const sync = useCallback(async () => {
    if (!bookId) return;
    try {
      applyStatus(await fetchBookStatus(bookId));
    } catch {
      // 离线时保留当前状态，提问时服务端仍会核对已读位置。
    }
  }, [bookId, applyStatus]);
  useIndexPolling(Boolean(book && indexing(book)), sync);

  useEffect(() => {
    const bus = typeof BroadcastChannel === "function" ? new BroadcastChannel("book-agent-progress") : null;
    channel.current = bus;
    const receive = (event: MessageEvent) => { if (event.data === bookId) void sync(); };
    const visible = () => { if (!document.hidden) void sync(); };
    bus?.addEventListener("message", receive);
    window.addEventListener("focus", sync);
    document.addEventListener("visibilitychange", visible);
    return () => {
      bus?.close();
      channel.current = null;
      window.removeEventListener("focus", sync);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [bookId, sync]);

  const announce = useCallback((id: string) => channel.current?.postMessage(id), []);

  async function retry(id: string) {
    try {
      applyStatus(await retryBookIndex(id));
      announce(id);
    } catch (error) {
      notify(errorMessage(error), true);
    }
  }

  async function mark(position: ReadingPosition) {
    if (!bookId || saving.has(bookId)) return false;
    const ticket = navigation.current;
    setSaving(active => new Set(active).add(bookId));
    try {
      const updated = await markBookProgress(bookId, position);
      applyStatus(updated);
      announce(bookId);
      if (ticket === navigation.current) {
        notify(`已标记第 ${position.chapter + 1} 节第 ${position.offset} 字之后。`);
      }
      return true;
    } catch (error) {
      if (ticket === navigation.current) notify(errorMessage(error), true);
      return false;
    } finally {
      setSaving(active => {
        const next = new Set(active);
        next.delete(bookId);
        return next;
      });
    }
  }

  return { book, openBook, goHome, applyStatus, announce, retry, mark, saving: !!bookId && saving.has(bookId) };
}
