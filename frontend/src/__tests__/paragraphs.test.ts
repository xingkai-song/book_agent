import { describe, expect, it } from "vitest";
import { buildParagraphSegments } from "../features/reader/paragraphs";

describe("buildParagraphSegments", () => {
  it("keeps plain paragraph as a single direct text token without inline nodes", () => {
    const plan = buildParagraphSegments(
      { start: 0, end: 5, text: "灯塔亮起了" },
      1,
      0,
      0,
      null,
    );
    expect(plan).toEqual({
      isSelected: false,
      hasInlineNodes: false,
      tokens: [{ type: "text", text: "灯塔亮起了" }],
    });
  });

  it("does not draw marker when offset is 0", () => {
    const plan = buildParagraphSegments(
      { start: 0, end: 4, text: "第一章。" },
      0,
      0,
      0,
      null,
    );
    expect(plan.hasInlineNodes).toBe(false);
  });

  it("slices Unicode code points accurately for overlapping marker and highlight", () => {
    const text = "🚢灯塔信号";
    const plan = buildParagraphSegments(
      { start: 10, end: 15, text },
      2,
      13,
      2,
      { chapter: 2, start: 11, end: 14 },
    );
    expect(plan.isSelected).toBe(true);
    expect(plan.hasInlineNodes).toBe(true);
    expect(plan.tokens).toEqual([
      { type: "text", text: "🚢" },
      { type: "mark", text: "灯塔" },
      { type: "marker" },
      { type: "mark", text: "信" },
      { type: "text", text: "号" },
    ]);
  });
});
