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

import type { Account } from "../shared/types/reader";

interface AppProps { account: Account; logout: () => void; error: string }

export function App({ account, logout, error }: AppProps) {
  const { notice, notify } = useNotice();
  const settings = useSettings(notify, account.id);
  const { open } = settings;
  const reading = useReadingProgress(notify);
  const { book, goHome } = reading;
  const shelf = useBookshelf(!book, notify, reading.announce);
  const chat = useConversation(book, reading.applyStatus, settings);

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
      {settings.visible && <SettingsDialog settings={settings} account={account} logout={logout} error={error} />}
      <ToastNotice notice={notice} />
    </>
  );
}
