import { useState } from "react";
import { bookCoverUrl } from "../../shared/api/client";
import type { BookStatus } from "../../shared/types/reader";
import { IndexStatus } from "../../shared/components/IndexStatus";

interface BookCardProps {
  book: BookStatus;
  onOpen: (bookId: string) => void;
  onRemove: (id: string) => void;
  onRetry: (bookId: string) => void;
}

export function BookCard({ book, onOpen, onRetry, onRemove }: BookCardProps) {
  const [coverFailed, setCoverFailed] = useState(false);

  return (
    <article className="book-card">
      <button type="button" className="book-open" disabled={!book.chapter_count} onClick={() => onOpen(book.id)}>
        <span className="cover">
          <span className="cover-title">{book.title}</span>
          {Boolean(book.has_cover) && !coverFailed && (
            <img
              src={bookCoverUrl(book.id)}
              alt=""
              loading="lazy"
              onError={() => setCoverFailed(true)}
            />
          )}
        </span>
        <span className="book-title">{book.title}</span>
        {book.author && <span className="book-author">{book.author}</span>}
      </button>
      <div className="book-state" data-book-id={book.id}>
        <IndexStatus book={book} onRetry={onRetry} />
      </div>
      <button className="button quiet" onClick={() => onRemove(book.id)}>移除</button>
    </article>
  );
}
