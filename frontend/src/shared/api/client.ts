import { parseAnswer } from "./answer";
import type {
  AskResponse,
  BookContents,
  BookStatus,
  ChapterBody,
  ConversationTurn,
  PublicSettings,
  ReadingPosition,
  SettingsInput,
} from "../types/reader";

export class ProgressChangedError extends Error {
  readonly book: BookStatus;

  constructor(message: string, book: BookStatus) {
    super(message);
    this.name = "ProgressChangedError";
    this.book = book;
  }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, options);
  const data = (await response.json()) as T & {
    error?: string;
    code?: string;
    book?: BookStatus;
  };
  if (response.status === 409 && data.code === "progress_changed" && data.book) {
    throw new ProgressChangedError(data.error || "已读位置已变化。", data.book);
  }
  if (!response.ok) {
    throw new Error(data.error || "请求未能完成。");
  }
  return data;
}

function post<T>(path: string, data: object): Promise<T> {
  return api<T>(path, {
    method: "POST",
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

export function markBookProgress(bookId: string, position: ReadingPosition): Promise<BookStatus> {
  return post<BookStatus>(`${bookPath(bookId)}/progress`, position);
}

export function retryBookIndex(bookId: string): Promise<BookStatus> {
  return post<BookStatus>(`${bookPath(bookId)}/retry`, {});
}

export async function askBook(
  bookId: string,
  payload: {
    question: string;
    history: ConversationTurn[];
    boundary: ReadingPosition;
  },
): Promise<AskResponse> {
  return parseAnswer(await post<unknown>(`${bookPath(bookId)}/ask`, payload), payload.boundary);
}

export function fetchSettings(): Promise<PublicSettings> {
  return api<PublicSettings>("/api/settings");
}

export function saveSettings(input: SettingsInput): Promise<PublicSettings> {
  return post<PublicSettings>("/api/settings", input);
}

export function testSettings(input: SettingsInput): Promise<{ ok: boolean }> {
  return post<{ ok: boolean }>("/api/settings/test", input);
}
