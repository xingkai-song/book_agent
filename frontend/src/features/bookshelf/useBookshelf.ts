import { useCallback, useEffect, useRef, useState } from "react";
import { api, bookPath, fetchBooks, retryBookIndex, uploadBook } from "../../shared/api/client";
import { EMPTY_FEEDBACK, errorMessage, type Notify } from "../../shared/feedback";
import { indexing, useIndexPolling } from "../../shared/hooks/useIndexPolling";
import type { BookStatus } from "../../shared/types/reader";

export function useBookshelf(visible: boolean, notify: Notify, announce: (id: string) => void) {
  const [books, setBooks] = useState<BookStatus[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadFeedback, setFeedback] = useState(EMPTY_FEEDBACK);
  const request = useRef(0);

  const refresh = useCallback(async () => {
    const id = ++request.current;
    const list = await fetchBooks();
    if (id !== request.current) return;
    setBooks(list);
    setLoaded(true);
  }, []);

  useEffect(() => {
    if (visible) void refresh().catch(error => setFeedback({ message: errorMessage(error), error: true }));
  }, [visible, refresh]);
  useIndexPolling(visible && books.some(indexing), refresh);

  async function upload(file?: File) {
    if (!file || uploading) return;
    if (!file.name.toLowerCase().endsWith(".epub")) {
      setFeedback({ message: "请选择 EPUB 文件。", error: true });
      return;
    }
    setUploading(true);
    setFeedback({ message: `正在解析《${file.name.replace(/\.epub$/i, "")}》…`, error: false });
    try {
      const created = await uploadBook(file);
      announce(created.id);
      await refresh();
      setFeedback({ message: "文件已收到，正文解析完成后即可打开。", error: false });
    } catch (error) {
      setFeedback({ message: errorMessage(error), error: true });
    } finally {
      setUploading(false);
    }
  }

  async function retry(id: string) {
    try {
      await retryBookIndex(id);
      announce(id);
      await refresh();
    } catch (error) {
      notify(errorMessage(error), true);
    }
  }

  async function onRemove(id: string) {
    if (!window.confirm("从我的书架移除这本书及其进度和对话？")) return;
    try {
      await api(bookPath(id), { method: "DELETE" });
      await refresh();
      setFeedback(EMPTY_FEEDBACK);
    } catch (e) { notify(errorMessage(e), true); }
  }

  return { onRemove, books, loaded, uploading, uploadFeedback, onUpload: upload, onRetryIndex: retry };
}
