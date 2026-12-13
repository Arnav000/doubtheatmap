import type { Limit } from "@/lib/rate-limit";

/** Marking limits: per student (from the signed cookie, not the IP, since a
 * class shares one NAT address) and a per-lecture ceiling. */
export function markLimits(participantId: string, lectureId: string): Limit[] {
  return [
    { key: `mark:participant:${participantId}`, max: 120, windowSeconds: 600 },
    { key: `mark:lecture:${lectureId}`, max: 6000, windowSeconds: 600 },
  ];
}

/** Explanation panel actions (open, answer, vote): per student and per lecture. */
export function studyLimits(participantId: string, lectureId: string): Limit[] {
  return [
    { key: `study:participant:${participantId}`, max: 300, windowSeconds: 600 },
    { key: `study:lecture:${lectureId}`, max: 12000, windowSeconds: 600 },
  ];
}
