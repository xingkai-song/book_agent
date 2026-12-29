import type { BookConversation, BookStatus, PassageEnd, ToolDetails } from "./types/reader";
import { SEARCH_ROUTES } from "./types/reader";

/** 引用和检索候选都按终点判断是否完全已读，刚好结束于当前边界的片段仍可使用。 */
export function outside(
  item: PassageEnd,
  book: Pick<BookStatus, "progress_chapter" | "progress_offset">,
): boolean {
  return (
    item.chapter > book.progress_chapter ||
    (item.chapter === book.progress_chapter && item.end > book.progress_offset)
  );
}

/** 回退越过某一轮的提问边界或任何证据时截断会话，并移除保留轮次内越界的检索候选。 */
export function filterConversationForProgress(
  conversation: BookConversation,
  book: Pick<BookStatus, "progress_chapter" | "progress_offset">,
): BookConversation {
  const firstUnsafe = conversation.turns.findIndex(
    (turn) =>
      outside({ chapter: turn.boundary.chapter, end: turn.boundary.offset }, book) ||
      turn.evidence.some((item) => outside(item, book)),
  );

  let nextTurns = conversation.turns;
  let nextNotice = conversation.notice;

  if (firstUnsafe !== -1) {
    nextTurns = conversation.turns.slice(0, firstUnsafe);
    nextNotice = {
      note:
        firstUnsafe === 0
          ? "已读位置已回退。请按当前进度重新提问。"
          : "已读位置已回退，超出当前进度的对话已清除。",
    };
  }

  let anyDetailsChanged = false;
  const sanitizedTurns = nextTurns.map((turn) => {
    if (!turn.retrieval) return turn;
    let callChanged = false;
    const calls = turn.retrieval.calls.map((call) => {
      let detailsChanged = false;
      let nextDetails: ToolDetails = call.details;
      for (const [route] of SEARCH_ROUTES) {
        const items = nextDetails[route];
        if (items?.some((item) => outside(item, book))) {
          if (!detailsChanged) {
            nextDetails = { ...nextDetails };
            detailsChanged = true;
          }
          nextDetails[route] = items.filter((item) => !outside(item, book));
        }
      }
      if (!detailsChanged) return call;
      callChanged = true;
      return { ...call, details: nextDetails };
    });
    if (!callChanged) return turn;
    anyDetailsChanged = true;
    return { ...turn, retrieval: { ...turn.retrieval, calls } };
  });

  if (firstUnsafe === -1 && !anyDetailsChanged) {
    return conversation;
  }
  return { turns: sanitizedTurns, notice: nextNotice };
}

export function formatReadPosition(
  book: Pick<BookStatus, "progress_chapter" | "progress_offset">,
  settingPosition: boolean,
): string {
  if (settingPosition) return "点击正文中刚读完的字符后方";
  if (book.progress_chapter || book.progress_offset) {
    return `已读至第 ${book.progress_chapter + 1} 节 · 第 ${book.progress_offset} 字`;
  }
  return "尚未标记已读位置";
}
