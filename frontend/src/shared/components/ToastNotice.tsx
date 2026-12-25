import type { FeedbackMessage } from "../types/reader";

interface ToastNoticeProps {
  notice: FeedbackMessage;
}

export function ToastNotice({ notice }: ToastNoticeProps) {
  return (
    <div
      id="notice"
      className="notice"
      role="status"
      hidden={!notice.message}
      data-error={String(notice.error)}
    >
      {notice.message}
    </div>
  );
}
