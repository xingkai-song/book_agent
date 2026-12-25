import { Fragment, memo } from "react";
import type { ChapterEntry } from "../../shared/types/reader";

interface TocPaneProps {
  open: boolean;
  chapters: ChapterEntry[];
  activeChapter: number | null;
  onSelectChapter: (chapterNumber: number) => void;
  onClose: (instant: boolean) => void;
}

export const TocPane = memo(function TocPane({
  open,
  chapters,
  activeChapter,
  onSelectChapter,
  onClose,
}: TocPaneProps) {
  let previousGroup = "";

  return (
    <aside
      id="toc"
      className={`toc pane${open ? " is-open" : ""}`}
      aria-label="书籍目录"
      inert={!open}
    >
      <div className="pane-heading">
        <h2>目录</h2>
        <button
          className="button quiet"
          id="toc-close"
          type="button"
          onClick={(event) => onClose(event.detail === 0)}
        >
          收起
        </button>
      </div>
      <nav id="toc-list" className="toc-list" aria-label="章节">
        {chapters.map((chapter) => {
          const showGroup = Boolean(chapter.group_title && chapter.group_title !== previousGroup);
          previousGroup = chapter.group_title;
          return (
            <Fragment key={chapter.number}>
              {showGroup && <div className="toc-group">{chapter.group_title}</div>}
              <button
                type="button"
                className="toc-entry"
                data-chapter={chapter.number}
                aria-current={activeChapter === chapter.number ? "location" : undefined}
                onClick={() => onSelectChapter(chapter.number)}
              >
                <span className="toc-order">{String(chapter.number + 1).padStart(2, "0")}</span>
                <span>{chapter.title}</span>
              </button>
            </Fragment>
          );
        })}
      </nav>
    </aside>
  );
});
