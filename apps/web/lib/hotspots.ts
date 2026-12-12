// Shapes returned by the AI service's hotspot routes (services/ai/app/api.py),
// passed through unchanged to the browser. Types only, so client components
// can import them.

export interface HotspotBox {
  /** Names the hotspot within one slide and grid size; used for snapshots. */
  key: string;
  /** Normalised to [0, 1]. */
  bbox: { x: number; y: number; w: number; h: number };
  markCount: number;
  uniqueStudents: number;
  /** Students counted through a "whole slide is confusing" mark. */
  wholeSlideStudents: number;
}

export interface LectureHotspots {
  grid: number;
  activeStudents: number;
  /** Unique students a cell needs to be part of a hotspot. */
  threshold: number;
  slides: { slideNumber: number; hotspots: HotspotBox[] }[];
}

export interface HotspotSnapshot {
  id: string;
  hotspot: HotspotBox;
  activeStudents: number;
}
