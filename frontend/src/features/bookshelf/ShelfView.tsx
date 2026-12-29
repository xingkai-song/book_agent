import { useRef } from "react";
import type { BookStatus, FeedbackMessage } from "../../shared/types/reader";
import { BookCard } from "./BookCard";

interface ShelfViewProps {
  loaded: boolean;
  books: BookStatus[];
  uploading: boolean;
  uploadFeedback: FeedbackMessage;
  onUpload: (file: File | undefined) => Promise<void>;
  onOpenBook: (bookId: string) => void;
  onRemove: (id: string) => void;
  onRetryIndex: (bookId: string) => void;
}

export function ShelfView({
  loaded,
  books,
  uploading,
  uploadFeedback,
  onUpload,
  onOpenBook,
  onRemove, onRetryIndex,
}: ShelfViewProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const triggerUpload = () => {
    fileInputRef.current?.click();
  };

  const handleFileChange = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    try {
      await onUpload(file);
    } finally {
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  const countText = !loaded
    ? "正在读取书架…"
    : books.length > 0
      ? `已导入 ${books.length} 本`
      : "书架为空";

  return (
    <main id="shelf" className="shelf">
      <div className="shelf-header">
        <div>
          <h1>我的书架</h1>
          <p id="shelf-count" className="muted">
            {countText}
          </p>
        </div>
        <button
          className="button primary upload-button"
          data-upload=""
          type="button"
          disabled={uploading}
          onClick={triggerUpload}
        >
          上传 EPUB
        </button>
      </div>
      <p
        id="upload-status"
        className="feedback"
        role="status"
        hidden={!uploadFeedback.message}
        data-error={String(uploadFeedback.error)}
      >
        {uploadFeedback.message}
      </p>
      <section id="empty-shelf" className="empty-shelf" hidden={!loaded || books.length > 0}>
        <div className="book-shape" aria-hidden="true">
          <i />
          <i />
          <i />
        </div>
        <h2>打开你的下一本书</h2>
        <p>上传 EPUB 后，从书架打开正文。标记已读位置，即可从读过的内容里寻找答案。</p>
        <button
          className="button primary"
          data-upload=""
          type="button"
          disabled={uploading}
          onClick={triggerUpload}
        >
          选择 EPUB 文件
        </button>
      </section>
      <div id="book-grid" className="book-grid">
        {books.map((book) => (
          <BookCard key={book.id} book={book} onOpen={onOpenBook} onRemove={onRemove} onRetry={onRetryIndex} />
        ))}
      </div>
      <input
        ref={fileInputRef}
        id="book-file"
        type="file"
        accept=".epub,application/epub+zip"
        hidden
        onChange={handleFileChange}
      />
    </main>
  );
}
