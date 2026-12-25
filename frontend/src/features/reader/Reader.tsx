import { useCallback } from "react";
import { TopBar } from "../../shared/components/TopBar";
import type { BookContents, PassageLocation, ReadingPosition } from "../../shared/types/reader";
import { AssistantPane } from "../conversation/AssistantPane";
import type { useConversation } from "../conversation/useConversation";
import { ChapterViewer } from "./ChapterViewer";
import { TocPane } from "./TocPane";
import { useChapter } from "./useChapter";
import { useReaderPanels } from "./useReaderPanels";

interface ReaderProps {
  book: BookContents;
  chat: ReturnType<typeof useConversation>;
  savingPosition: boolean;
  onMark: (position: ReadingPosition) => Promise<boolean>;
  onRetry: (id: string) => void;
  onGoHome: () => void;
  onOpenSettings: () => void;
}

export function Reader({ book, chat, savingPosition, onMark, onRetry, onGoHome, onOpenSettings }: ReaderProps) {
  const page = useChapter(book);
  const ui = useReaderPanels(page.settingPosition, page.setMarking);
  const { panels, mobile, setPanels, focus, tocButton } = ui;
  const { jumpTo, setMarking } = page;
  const markDisabled = !!chat.pending || savingPosition;

  const cite = useCallback((passage: PassageLocation) => {
    jumpTo(passage, panels.assistant);
    if (mobile) setPanels({ directory: false, assistant: false, instant: false });
  }, [jumpTo, panels.assistant, mobile, setPanels]);

  function restore() {
    page.returnToReading();
    if (mobile && page.origin?.assistantOpen) {
      ui.assistant(true);
      ui.focus.current = ui.askButton.current;
    } else {
      ui.focus.current = page.chapterScrollRef.current;
    }
  }

  async function markOffset(offset: number) {
    if (!page.settingPosition || !page.chapter || markDisabled) return;
    if (await onMark({ chapter: page.chapter.number, offset })) setMarking(false);
  }

  const closeDirectory = useCallback((instant: boolean) => {
    focus.current = tocButton.current;
    setPanels(current => ({ ...current, directory: false, instant }));
  }, [focus, tocButton, setPanels]);

  const select = useCallback((number: number) => {
    if (mobile) closeDirectory(false);
    void page.showChapter(number);
  }, [mobile, closeDirectory, page.showChapter]);

  return (
    <>
      <TopBar onGoHome={onGoHome} onOpenSettings={onOpenSettings}>
        <button ref={ui.tocButton} className="button quiet" id="toc-toggle" type="button"
          aria-expanded={panels.directory} aria-controls="toc"
          onClick={event => ui.directory(!panels.directory, event.detail === 0)}>目录</button>
        <span id="current-title">{book.title}</span>
        <button ref={ui.askButton} className="button quiet" id="ask-toggle" type="button"
          aria-expanded={panels.assistant} aria-controls="assistant"
          onClick={event => ui.assistant(!panels.assistant, event.detail === 0)}>问答</button>
      </TopBar>
      <main id="reader" className={`reader${panels.instant ? " instant-panels" : ""}`}>
        <div id="drawer-scrim" className="drawer-scrim"
          hidden={!mobile || (!panels.directory && !panels.assistant)}
          onClick={event => panels.directory ? ui.directory(false, event.detail === 0) : ui.assistant(false, event.detail === 0)}
        />
        <TocPane open={panels.directory} chapters={book.chapters} activeChapter={page.chapter?.number ?? null}
          onSelectChapter={select} onClose={closeDirectory}
        />
        <ChapterViewer
          book={book} chapter={page.chapter} highlight={page.highlight}
          chapterStatus={page.chapterStatus} settingPosition={page.settingPosition}
          markDisabled={markDisabled} hasCitationOrigin={!!page.origin}
          scrollRequest={page.scrollRequest} chapterScrollRef={page.chapterScrollRef}
          markToggleRef={ui.markButton} onToggleMarking={() => setMarking(value => !value)}
          onReturnToReading={restore} onMarkOffset={markOffset} onSelectChapter={page.showChapter}
        />
        <AssistantPane
          open={panels.assistant} book={book} chat={chat} savingPosition={savingPosition}
          questionRef={ui.question} onRetryIndex={onRetry} onJumpTo={cite}
          onClose={instant => ui.assistant(false, instant)}
          onSubmit={() => {
            if (!chat.draft.trim() || markDisabled) return;
            setMarking(false);
            void chat.submit();
          }}
        />
      </main>
    </>
  );
}
