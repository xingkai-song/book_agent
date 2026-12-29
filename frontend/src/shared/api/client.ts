import type { BookContents, BookStatus, ChapterBody, ReadingPosition, Task } from "../types/reader";

let account: number | null = null;
export function setAccount(id: number | null) { account = id; }

export class ResourceMissing extends Error {}
class TemporaryFailure extends Error {}

export function isTransient(error: unknown): boolean {
  return error instanceof TypeError || error instanceof SyntaxError || error instanceof TemporaryFailure;
}

export class ProgressChangedError extends Error {
  readonly book: BookStatus;

  constructor(message: string, book: BookStatus) {
    super(message);
    this.name = "ProgressChangedError";
    this.book = book;
  }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  const owner = account;
  if (owner != null) headers.set("X-Reader", String(owner));
  const csrf = document.cookie.match(/(?:^|; *)csrftoken=([^;]+)/)?.[1];
  if (csrf && options.method) headers.set("X-CSRFToken", csrf);
  const response = await fetch(path, { ...options, headers, credentials: "same-origin" });
  if (owner !== account) throw new Error("账号已切换。");
  if (response.status === 401 && owner !== null) window.dispatchEvent(new Event("session-ended"));
  if (!response.ok && !response.headers.get("content-type")?.includes("json")) {
    if (response.status >= 500) throw new TemporaryFailure("服务暂时不可用，请稍后重试。");
    throw new Error(response.status === 429 ? "操作过于频繁，请稍后重试。" : "请求失败，请稍后重试。");
  }
  const data = (await response.json()) as T & {
    error?: string;
    code?: string;
    book?: BookStatus;
  };
  if (response.status >= 500) throw new TemporaryFailure(data.error || "服务暂时不可用，请稍后重试。");
  if (response.status === 404) throw new ResourceMissing("资源已移除或无权访问。");
  if (response.status === 409 && data.code === "progress_changed" && data.book) {
    throw new ProgressChangedError(data.error || "已读位置已变化。", data.book);
  }
  if (!response.ok) {
    throw new Error(data.error || "请求未能完成。");
  }
  return data;
}

export function post<T>(path: string, data: object, method = "POST"): Promise<T> {
  return api<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export function bookPath(bookId: string): string {
  return `/api/books/${bookId}`;
}

export function bookCoverUrl(bookId: string): string {
  return `${bookPath(bookId)}/cover`;
}

export function fetchBooks(): Promise<BookStatus[]> {
  return api<BookStatus[]>("/api/books");
}

export function uploadBook(file: File): Promise<BookStatus> {
  return api<BookStatus>("/api/books", {
    method: "POST",
    headers: { "Content-Type": "application/epub+zip" },
    body: file,
  });
}

export function fetchBookContents(bookId: string): Promise<BookContents> {
  return api<BookContents>(bookPath(bookId));
}

export function fetchBookStatus(bookId: string): Promise<BookStatus> {
  return api<BookStatus>(`${bookPath(bookId)}/status`);
}

export function fetchChapter(bookId: string, chapterNumber: number): Promise<ChapterBody> {
  return api<ChapterBody>(`${bookPath(bookId)}/chapters/${chapterNumber}`);
}

export function markBookProgress(bookId: string, position: ReadingPosition, revision: number): Promise<BookStatus> {
  return post<BookStatus>(`${bookPath(bookId)}/progress`, { ...position, progress_revision: revision }, "PUT");
}

export function retryBookIndex(bookId: string): Promise<BookStatus> {
  return post<BookStatus>(`${bookPath(bookId)}/retry`, {});
}

export async function askBook(bookId: string, body: object): Promise<Task> {
  const owner = account;
  const send = () => post<Task>(bookPath(bookId) + "/questions", body);
  try { return await send(); }
  catch (e) {
    // 首次响应可能已丢失，只用相同请求编号重试一次。
    if (isTransient(e) && owner === account) return send();
    throw e;
  }
}
