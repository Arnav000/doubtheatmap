// Pure heatmap helpers, shared by the server (binning) and the browser
// (colours). No database or Next.js imports, so they're unit-tested directly.

export const GRID_SIZES = [8, 12, 16] as const;
export const DEFAULT_GRID = 12;

export interface MarkPoint {
  x: number;
  y: number;
  participantId: string;
}

export interface HeatGrid {
  size: number;
  /** Row-major, `size * size` cells: unique students who marked each cell. */
  cells: number[];
  max: number;
}

/** The cell index for a coordinate in [0, 1]; 1.0 falls into the last cell. */
export function cellIndex(value: number, size: number): number {
  return Math.min(Math.max(Math.floor(value * size), 0), size - 1);
}

/**
 * Bins raw points into a `size × size` grid, counting **unique students** per
 * cell, not taps: three taps by one student in the same cell count once.
 * Phase 2's hotspot threshold is defined on unique students too.
 */
export function binMarks(points: MarkPoint[], size: number): HeatGrid {
  const students = Array.from({ length: size * size }, () => new Set<string>());
  for (const p of points) {
    students[cellIndex(p.y, size) * size + cellIndex(p.x, size)].add(p.participantId);
  }
  const cells = students.map((s) => s.size);
  return { size, cells, max: Math.max(0, ...cells) };
}

/** Clamps a requested grid size to one of the supported sizes. */
export function parseGridSize(raw: string | null): number {
  const n = Number(raw);
  return (GRID_SIZES as readonly number[]).includes(n) ? n : DEFAULT_GRID;
}

/**
 * Heat colour for intensity `t` in [0, 1], built from the theme's heat tokens:
 * cool below 0.5, then warm, then hot. Returns null for zero (no overlay).
 */
export function heatColor(t: number): string | null {
  if (!(t > 0)) return null;
  const clamped = Math.min(t, 1);
  const [from, to, local] =
    clamped < 0.5
      ? ["var(--color-heat-cool)", "var(--color-heat-warm)", clamped / 0.5]
      : ["var(--color-heat-warm)", "var(--color-heat-hot)", (clamped - 0.5) / 0.5];
  return `color-mix(in oklab, ${to} ${Math.round(local * 100)}%, ${from})`;
}
