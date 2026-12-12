import { describe, expect, it } from "vitest";
import { binMarks, cellIndex, heatColor, parseGridSize } from "@/lib/heatmap";
import { liveEtag } from "@/lib/live";
import { MarkInput } from "@/lib/marks";

const SLIDE = "6f1c2b9e-8f1a-4c2d-9b3e-1a2b3c4d5e6f";

describe("binMarks", () => {
  it("counts unique students per cell, not taps", () => {
    const grid = binMarks(
      [
        { x: 0.1, y: 0.1, participantId: "a" },
        { x: 0.12, y: 0.11, participantId: "a" },
        { x: 0.13, y: 0.09, participantId: "b" },
        { x: 0.9, y: 0.9, participantId: "a" },
      ],
      4,
    );
    expect(grid.cells).toHaveLength(16);
    expect(grid.cells[0]).toBe(2);
    expect(grid.cells[15]).toBe(1);
    expect(grid.max).toBe(2);
    expect(grid.cells.reduce((a, b) => a + b, 0)).toBe(3);
  });

  it("puts x = 1 and y = 1 in the last cell", () => {
    expect(cellIndex(1, 12)).toBe(11);
    expect(cellIndex(0, 12)).toBe(0);
    const grid = binMarks([{ x: 1, y: 1, participantId: "a" }], 3);
    expect(grid.cells[8]).toBe(1);
  });

  it("is row-major: y picks the row", () => {
    const grid = binMarks([{ x: 0.1, y: 0.6, participantId: "a" }], 2);
    expect(grid.cells).toEqual([0, 0, 1, 0]);
  });

  it("handles an empty slide", () => {
    expect(binMarks([], 8)).toEqual({ size: 8, cells: Array(64).fill(0), max: 0 });
  });
});

describe("parseGridSize", () => {
  it("accepts supported sizes and falls back to the default", () => {
    expect(parseGridSize("16")).toBe(16);
    expect(parseGridSize("13")).toBe(12);
    expect(parseGridSize(null)).toBe(12);
    expect(parseGridSize("1e9")).toBe(12);
  });
});

describe("heatColor", () => {
  it("is empty for zero and mixes the heat tokens otherwise", () => {
    expect(heatColor(0)).toBeNull();
    expect(heatColor(Number.NaN)).toBeNull();
    expect(heatColor(0.25)).toContain("var(--color-heat-cool)");
    expect(heatColor(1)).toBe("color-mix(in oklab, var(--color-heat-hot) 100%, var(--color-heat-warm))");
  });
});

describe("MarkInput", () => {
  it("accepts a point in the slide or a whole-slide mark", () => {
    expect(MarkInput.safeParse({ slideId: SLIDE, x: 0, y: 1 }).success).toBe(true);
    expect(MarkInput.safeParse({ slideId: SLIDE, wholeSlide: true }).success).toBe(true);
  });

  it("rejects points outside the slide, non-numbers and bad ids", () => {
    expect(MarkInput.safeParse({ slideId: SLIDE, x: 1.01, y: 0.5 }).success).toBe(false);
    expect(MarkInput.safeParse({ slideId: SLIDE, x: -0.1, y: 0.5 }).success).toBe(false);
    expect(MarkInput.safeParse({ slideId: SLIDE, x: "0.5", y: 0.5 }).success).toBe(false);
    expect(MarkInput.safeParse({ slideId: SLIDE, x: Number.NaN, y: 0.5 }).success).toBe(false);
    expect(MarkInput.safeParse({ slideId: "slide-1", x: 0.5, y: 0.5 }).success).toBe(false);
    expect(MarkInput.safeParse({ slideId: SLIDE, wholeSlide: false }).success).toBe(false);
  });
});

describe("liveEtag", () => {
  it("changes with the slide", () => {
    expect(liveEtag(null)).toBe('"live-off"');
    expect(liveEtag(3)).not.toBe(liveEtag(4));
  });
});
