import { useEffect } from "react";
import { ShelfView } from "../features/bookshelf/ShelfView";
import { useBookshelf } from "../features/bookshelf/useBookshelf";
import { useConversation } from "../features/conversation/useConversation";
import { Reader } from "../features/reader/Reader";
import { useReadingProgress } from "../features/reader/useReadingProgress";
import { SettingsDialog } from "../features/settings/SettingsDialog";
import { useSettings } from "../features/settings/useSettings";
import { ToastNotice } from "../shared/components/ToastNotice";
import { TopBar } from "../shared/components/TopBar";
import { useNotice } from "../shared/hooks/useNotice";

export function App() {
  const { notice, notify } = useNotice();
  const { open, ...settings } = useSettings(notify);
  const reading = useReadingProgress(notify);
  const { book, goHome } = reading;
  const shelf = useBookshelf(!book, notify, reading.announce);
  // 阅读视图随书籍切换而卸载，会话和进行中的请求保留到本标签页关闭或刷新。
  const chat = useConversation(book, reading.applyStatus);

  useEffect(() => {
    document.title = book ? `${book.title} · 书伴` : "书伴";
  }, [book?.title]);

  return (
    <>
      {book ? (
        <Reader
          key={book.id}
          book={book}
          chat={chat}
          savingPosition={reading.saving}
          onMark={reading.mark}
          onRetry={reading.retry}
          onGoHome={goHome}
          onOpenSettings={open}
        />
      ) : (
        <>
          <TopBar onGoHome={goHome} onOpenSettings={open} />
          <ShelfView {...shelf} onOpenBook={reading.openBook} />
        </>
      )}
      <SettingsDialog {...settings} />
      <ToastNotice notice={notice} />
    </>
  );
}
