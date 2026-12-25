type CaretPositionLike = { offsetNode: Node; offset: number };
type DocumentWithCaret = Document & {
  caretPositionFromPoint?: (x: number, y: number) => CaretPositionLike | null;
  caretRangeFromPoint?: (x: number, y: number) => Range | null;
};

/** 从点击位置计算段内 Unicode 字符偏移，与后端章内字符坐标保持一致。 */
export function clickedOffset(
  event: { clientX: number; clientY: number },
  paragraph: HTMLElement,
): number | null {
  const doc = document as DocumentWithCaret;
  const caret = doc.caretPositionFromPoint?.(event.clientX, event.clientY) ?? null;
  const rangeAtPoint = !caret ? (doc.caretRangeFromPoint?.(event.clientX, event.clientY) ?? null) : null;
  const node = caret?.offsetNode ?? rangeAtPoint?.startContainer;
  const offset = caret?.offset ?? rangeAtPoint?.startOffset;
  if (!node || offset === undefined || !paragraph.contains(node)) return null;

  const range = document.createRange();
  range.selectNodeContents(paragraph);
  range.setEnd(node, offset);
  return Number(paragraph.dataset.start) + Array.from(range.toString()).length;
}
