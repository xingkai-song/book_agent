import type { BookStatus, IndexState } from "../types/reader";

const INDEX_LABELS: Record<IndexState, string> = {
  queued: "正在建立索引",
  building: "正在建立索引",
  failed: "索引建立失败",
  outdated: "索引需要更新",
  ready: "索引已就绪",
};

interface IndexStatusProps {
  book: BookStatus;
  onRetry: (bookId: string) => void;
}

export function IndexStatus({ book, onRetry }: IndexStatusProps) {
  const label = INDEX_LABELS[book.index_state];

  return (
    <>
      <div className="progress-caption">
        <span>{label}</span>
        <span>
          {book.indexed.toLocaleString()} / {book.total.toLocaleString()} 块
        </span>
      </div>
      {book.index_state === "outdated" ? (
        <p className="index-detail">请在书架重新上传同一份 EPUB。阅读进度会保留。</p>
      ) : (
        <>
          {book.index_state !== "ready" && (
            <progress
              max={book.total}
              value={book.indexed}
              aria-label={`${book.title}的向量索引进度`}
            />
          )}
          {book.index_state === "failed" && (
            <>
              <p className="index-detail">{book.index_error || "请重试建立索引。"}</p>
              <button
                type="button"
                className="button secondary retry"
                onClick={() => onRetry(book.id)}
              >
                重试
              </button>
            </>
          )}
        </>
      )}
    </>
  );
}
