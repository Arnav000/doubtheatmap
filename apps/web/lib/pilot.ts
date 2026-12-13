// Pure rules for the Phase 6 pilot: which arm a student is in for a region,
// and when two hotspot snapshots are the same region. No database here, so
// unit tests and the Python analysis (services/ai/eval/pilot.py) can pin them.
import { createHash } from "node:crypto";
import type { Box } from "@/lib/explanations";
import type { Arm } from "@/lib/study-types";

/**
 * The arm for one student and one region in a holdout lecture (D-044):
 * SHA-256 of `${participantId}:${hotspotId}` (both lowercase UUIDs), and the
 * last byte of the digest decides: even is treatment, odd is control.
 * Computed on the server only; the client never sends or chooses it.
 */
export function armFor(participantId: string, hotspotId: string): Exclude<Arm, "open"> {
  const digest = createHash("sha256").update(`${participantId.toLowerCase()}:${hotspotId.toLowerCase()}`).digest();
  return digest[digest.length - 1] % 2 === 0 ? "treatment" : "control";
}

/** Intersection over union of two boxes in slide fractions. */
export function iou(a: Box, b: Box): number {
  const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
  const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
  if (w <= 0 || h <= 0) return 0;
  const inter = w * h;
  return inter / (a.w * a.h + b.w * b.h - inter);
}

/** Two snapshots on one slide count as one region when they overlap by half or more. */
export const SAME_REGION_IOU = 0.5;
export const sameRegion = (a: Box, b: Box) => iou(a, b) >= SAME_REGION_IOU;

/**
 * Keeps one item per region: the first seen, so pass items newest first.
 * Two approved explanations can exist for one region when it was snapshotted
 * twice (D-033); students only see the latest.
 */
export function latestPerRegion<T extends { slideNumber: number; bbox: Box }>(newestFirst: T[]): T[] {
  const kept: T[] = [];
  for (const item of newestFirst) {
    if (!kept.some((k) => k.slideNumber === item.slideNumber && sameRegion(k.bbox, item.bbox))) kept.push(item);
  }
  return kept;
}
