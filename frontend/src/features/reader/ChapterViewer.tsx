import { Fragment, memo, useLayoutEffect, useRef } from "react";
import type {
  BookContents,
  ChapterBody,
  FeedbackMessage,
  PassageLocation,
} from "../../shared/types/reader";
import { clickedOffset } from "./caret";
import { buildParagraphSegments } from "./paragraphs";
import { formatReadPosition } from "../../shared/progress";

export interface ChapterScrollRequest {
  id: number;
  scrollTop: number;
  at: number | null;
  focusCitation: boolean;
}

interface ChapterViewerProps {
  book: BookContents | null;
  chapter: ChapterBody | null;
  highlight: PassageLocation | null;
  chapterStatus: FeedbackMessage;
  settingPosition: boolean;
  markDisabled: boolean;
  hasCitationOrigin: boolean;
  scrollRequest: ChapterScrollRequest | null;
  chapterScrollRef: React.RefObject<HTMLDivElement | null>;
  markToggleRef: React.RefObject<HTMLButtonElement | null>;
  onToggleMarking: () => void;
  onReturnToReading: () => void;
  onMarkOffset: (offset: number) => void;
  onSelectChapter: (chapterNumber: number) => void;
}

export function ChapterViewer({
  book,
  chapter,
  highlight,
  chapterStatus,
  settingPosition,
  markDisabled,
  hasCitationOrigin,
  scrollRequest,
  chapterScrollRef,
  markToggleRef,
  onToggleMarking,
  onReturnToReading,
  onMarkOffset,
  onSelectChapter,
}: ChapterViewerProps) {
  const chapterTextRef = useRef<HTMLDivElement | null>(null);
  const lastHandledScrollIdRef = useRef<number>(-1);

  useLayoutEffect(() => {
    if (!chapter || !scrollRequest || scrollRequest.id === lastHandledScrollIdRef.current) return;
    lastHandledScrollIdRef.current = scrollRequest.id;
    const scroller = chapterScrollRef.current;
    if (!scroller) return;
    scroller.scrollTop = scrollRequest.scrollTop;

    if (scrollRequest.at !== null) {
      const textEl = chapterTextRef.current;
      const paragraphs = textEl
        ? (Array.from(textEl.children) as HTMLParagraphElement[])
        : [];
      const target =
        paragraphs.find((node) => Number(node.dataset.end) > scrollRequest.at!) ??
        paragraphs.at(-1);
      if (target) {
        const top =
          target.getBoundingClientRect().top -
          scroller.getBoundingClientRect().top +
          scroller.scrollTop -
          22;
        scroller.scrollTo({ top, behavior: "instant" });
        if (scrollRequest.focusCitation) {
          target.focus({ preventScroll: true });
        }
      }
    }
  }, [chapter, scrollRequest, chapterScrollRef]);

  const handleTextClick = (event: React.MouseEvent<HTMLDivElement>) => {
    if (!settingPosition) return;
    if (!(event.target instanceof Element)) return;
    const paragraph = event.target.closest<HTMLParagraphElement>("p[data-start]");
    if (!paragraph) return;
    const offset = clickedOffset(event.nativeEvent, paragraph);
    if (offset !== null) onMarkOffset(offset);
  };

  const chapterNumberText = chapter
    ? [chapter.group_title, `第 ${chapter.number + 1} 节`].filter(Boolean).join(" · ")
    : "";

  return (
    <article className="reading" aria-labelledby="chapter-title">
      <div className="reading-tools">
        <div className="reading-location">
          <button
            className="button secondary"
            id="return-to-reading"
            type="button"
            hidden={!hasCitationOrigin}
            onClick={onReturnToReading}
          >
            返回阅读位置
          </button>
          <span id="read-position" className="muted">
            {book ? formatReadPosition(book, settingPosition) : ""}
          </span>
        </div>
        <button
          ref={markToggleRef}
          className="button secondary"
          id="mark-toggle"
          type="button"
          aria-pressed={settingPosition}
          disabled={markDisabled}
          onClick={onToggleMarking}
        >
          {settingPosition ? "取消标记" : "标记已读位置"}
        </button>
      </div>
      <div
        ref={chapterScrollRef}
        id="chapter-scroll"
        className="chapter-scroll"
        tabIndex={0}
        aria-label="正文"
      >
        <div className="chapter-inner">
          <p id="chapter-number" className="chapter-number">
            {chapterNumberText}
          </p>
          <h1 id="chapter-title" className="chapter-title">
            {chapter ? chapter.title : "正在打开正文…"}
          </h1>
          <p
            id="chapter-status"
            className="feedback"
            role="status"
            hidden={!chapterStatus.message}
            data-error={String(chapterStatus.error)}
          >
            {chapterStatus.message}
          </p>
          <div
            ref={chapterTextRef}
            id="chapter-text"
            className={`chapter-text${settingPosition ? " is-marking" : ""}`}
            onClick={handleTextClick}
          >
            {chapter && book && (
              <ChapterText chapter={chapter} highlight={highlight}
                markedChapter={book.progress_chapter} markedOffset={book.progress_offset} />
            )}
          </div>
          <nav className="chapter-nav" aria-label="切换章节">
            <button
              id="previous-chapter"
              className="button secondary"
              type="button"
              disabled={!chapter || chapter.number === 0}
              onClick={() => chapter && onSelectChapter(chapter.number - 1)}
            >
              上一章
            </button>
            <button
              id="next-chapter"
              className="button secondary"
              type="button"
              disabled={!chapter || !book || chapter.number >= book.chapter_count - 1}
              onClick={() => chapter && onSelectChapter(chapter.number + 1)}
            >
              下一章
            </button>
          </nav>
        </div>
      </div>
    </article>
  );
}

// 输入问题、打开抽屉和索引轮询都不改变正文，避免逐段重复计算标记和引用。
const ChapterText = memo(function ChapterText({ chapter, highlight, markedChapter, markedOffset }: {
  chapter: ChapterBody;
  highlight: PassageLocation | null;
  markedChapter: number;
  markedOffset: number;
}) {
  return chapter.paragraphs.map((paragraph) => {
    const plan = buildParagraphSegments(
      paragraph,
      markedChapter,
      markedOffset,
      chapter.number,
      highlight,
    );
    return (
      <p
        key={`${chapter.number}-${paragraph.start}`}
        data-start={paragraph.start}
        data-end={paragraph.end}
        tabIndex={-1}
        className={plan.isSelected ? "is-selected" : undefined}
      >
        {!plan.hasInlineNodes
          ? paragraph.text
          : plan.tokens.map((token, index) => {
              if (token.type === "marker") {
                return (
                  <span
                    key={`m-${index}`}
                    className="read-marker"
                    aria-label="已读位置"
                  />
                );
              }
              if (token.type === "mark") {
                return (
                  <mark key={`h-${index}`} className="cited-text">
                    {token.text}
                  </mark>
                );
              }
              return <Fragment key={`t-${index}`}>{token.text}</Fragment>;
            })}
      </p>
    );
  });
});
