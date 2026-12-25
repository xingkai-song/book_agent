import type { FeedbackMessage } from "./types/reader";

export type Notify = (message: string, error?: boolean) => void;
export const EMPTY_FEEDBACK: FeedbackMessage = { message: "", error: false };
export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "请求未能完成。";
}
