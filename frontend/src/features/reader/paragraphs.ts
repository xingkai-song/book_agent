import type { Paragraph, PassageLocation } from "../../shared/types/reader";

export type ParagraphToken =
  | { type: "marker" }
  | { type: "text"; text: string }
  | { type: "mark"; text: string };

export interface ParagraphRenderPlan {
  isSelected: boolean;
  hasInlineNodes: boolean;
  tokens: ParagraphToken[];
}

export function buildParagraphSegments(
  paragraph: Paragraph,
  markedChapter: number,
  markedOffset: number,
  chapterNumber: number,
  highlight: PassageLocation | null,
): ParagraphRenderPlan {
  const selected = highlight?.chapter === chapterNumber ? highlight : null;
  const drawMarker =
    markedChapter === chapterNumber &&
    markedOffset >= paragraph.start &&
    markedOffset <= paragraph.end &&
    markedOffset !== 0;
  const highlighted =
    selected !== null && selected.start < paragraph.end && selected.end > paragraph.start;

  if (!drawMarker && !highlighted) {
    return {
      isSelected: false,
      hasInlineNodes: false,
      tokens: [{ type: "text", text: paragraph.text }],
    };
  }

  const points = new Set<number>([paragraph.start, paragraph.end]);
  if (drawMarker) points.add(markedOffset);
  if (highlighted && selected) {
    points.add(Math.max(paragraph.start, selected.start));
    points.add(Math.min(paragraph.end, selected.end));
  }

  const bounds = [...points].sort((a, b) => a - b);
  // Array.from 按 Unicode 码点切分，遇到扩展汉字或 emoji 也能与 Python 的字符坐标对齐。
  const chars = Array.from(paragraph.text);
  const tokens: ParagraphToken[] = [];

  for (const [i, from] of bounds.entries()) {
    if (drawMarker && markedOffset === from) {
      tokens.push({ type: "marker" });
    }
    if (i + 1 === bounds.length) break;
    const to = bounds[i + 1];
    const text = chars.slice(from - paragraph.start, to - paragraph.start).join("");
    if (text) {
      if (highlighted && selected && from >= selected.start && to <= selected.end) {
        tokens.push({ type: "mark", text });
      } else {
        tokens.push({ type: "text", text });
      }
    }
  }

  return {
    isSelected: highlighted,
    hasInlineNodes: true,
    tokens,
  };
}
