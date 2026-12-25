import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { fetchChapter } from "../../shared/api/client";
import { EMPTY_FEEDBACK, errorMessage } from "../../shared/feedback";
import { outside } from "../../shared/progress";
import type { BookContents, ChapterBody, CitationOrigin, PassageLocation } from "../../shared/types/reader";
import type { ChapterScrollRequest } from "./ChapterViewer";

// Reader 以书号为 key。浏览位置独立于已读位置，跨标签页更新不能强制翻页。
export function useChapter(book: BookContents) {
  const [chapter, setChapter] = useState<ChapterBody | null>(null);
  const [chapterStatus, setStatus] = useState(EMPTY_FEEDBACK);
  const [highlight, setHighlight] = useState<PassageLocation | null>(null);
  const [origin, setOrigin] = useState<CitationOrigin | null>(null);
  const [scrollRequest, setScroll] = useState<ChapterScrollRequest | null>(null);
  const [settingPosition, setMarking] = useState(false);
  const chapterScrollRef = useRef<HTMLDivElement>(null);
  const request = useRef(0);
  const pendingCitation = useRef<PassageLocation | null>(null);
  const [initial] = useState({ number: book.progress_chapter, at: book.progress_offset || null });

  useLayoutEffect(() => {
    if (highlight && outside(highlight, book)) setHighlight(null);
    if (pendingCitation.current && outside(pendingCitation.current, book)) {
      request.current++;
      pendingCitation.current = null;
      setOrigin(null);
    }
  }, [book, highlight]);

  const showChapter = useCallback(async (
    number: number, at: number | null = null, citation: PassageLocation | null = null,
  ) => {
    if (number < 0 || number >= book.chapter_count) return;
    const id = ++request.current;
    pendingCitation.current = citation;
    setMarking(false);
    setStatus(EMPTY_FEEDBACK);
    try {
      const loaded = await fetchChapter(book.id, number);
      if (id !== request.current) return;
      setChapter(loaded);
      setHighlight(citation);
      setScroll({ id, at, scrollTop: 0, focusCitation: !!citation });
    } catch (error) {
      if (id === request.current) setStatus({ message: errorMessage(error), error: true });
    } finally {
      if (id === request.current) pendingCitation.current = null;
    }
  }, [book.id, book.chapter_count]);

  useEffect(() => {
    void showChapter(initial.number, initial.at);
    return () => { request.current++; };
  }, [initial, showChapter]);

  const jumpTo = useCallback((passage: PassageLocation, assistantOpen: boolean) => {
    if (!chapter || outside(passage, book)) return;
    const scrollTop = chapterScrollRef.current?.scrollTop ?? 0;
    setOrigin(current => current ?? { chapter, scrollTop, assistantOpen });
    void showChapter(passage.chapter, passage.start, passage);
  }, [chapter, book, showChapter]);

  function returnToReading() {
    if (!origin) return;
    pendingCitation.current = null;
    setMarking(false);
    setStatus(EMPTY_FEEDBACK);
    setOrigin(null);
    setChapter(origin.chapter);
    setHighlight(null);
    setScroll({ id: ++request.current, at: null, scrollTop: origin.scrollTop, focusCitation: false });
  }

  return {
    chapter, chapterStatus, chapterScrollRef, highlight, origin, scrollRequest, settingPosition,
    showChapter, jumpTo, returnToReading, setMarking,
  };
}
