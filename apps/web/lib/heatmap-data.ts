// Teacher-side heatmap queries. Like lib/marks.ts, these take the client and
// ids explicitly so the database tests can call them.
import type { PrismaClient } from "@/lib/generated/prisma/client";
import { binMarks, type HeatGrid } from "@/lib/heatmap";

/** A student counts as active if their page polled within this window.
 * services/ai/app/lecture_hotspots.py uses the same value for the hotspot threshold. */
export const ACTIVE_WINDOW_SECONDS = 120;

export interface SlideSummary {
  slideNumber: number;
  /** Unique students with any mark on the slide. */
  students: number;
  marks: number;
  wholeSlide: number;
}

export interface LectureHeatmap {
  currentSlide: number | null;
  joined: number;
  active: number;
  slides: SlideSummary[];
  /** The grid for the requested slide (whole-slide marks are not in it). */
  slide: { slideNumber: number; grid: HeatGrid; wholeSlide: number } | null;
}

/**
 * The live picture of one lecture, or null if it isn't this teacher's.
 * Filtering by teacherId makes another teacher's lecture look missing.
 */
export async function lectureHeatmap(
  client: PrismaClient,
  teacherId: string,
  lectureId: string,
  slideNumber: number,
  gridSize: number,
): Promise<LectureHeatmap | null> {
  const lecture = await client.lecture.findFirst({
    where: { id: lectureId, teacherId },
    select: { id: true, currentSlide: true },
  });
  if (!lecture) return null;

  const activeSince = new Date(Date.now() - ACTIVE_WINDOW_SECONDS * 1000);
  const [slides, joined, active, points] = await Promise.all([
    client.$queryRaw<SlideSummary[]>`
      SELECT s."slideNumber",
             COUNT(DISTINCT m."participantId")::int AS "students",
             COUNT(m."id")::int AS "marks",
             (COUNT(m."id") FILTER (WHERE m."wholeSlide"))::int AS "wholeSlide"
      FROM "Slide" s
      LEFT JOIN "ConfusionMark" m ON m."slideId" = s."id"
      WHERE s."lectureId" = ${lecture.id}::uuid
      GROUP BY s."slideNumber"
      ORDER BY s."slideNumber"`,
    client.participant.count({ where: { lectureId: lecture.id } }),
    client.participant.count({ where: { lectureId: lecture.id, lastSeenAt: { gte: activeSince } } }),
    client.confusionMark.findMany({
      where: { slide: { lectureId: lecture.id, slideNumber }, wholeSlide: false },
      select: { x: true, y: true, participantId: true },
    }),
  ]);

  const summary = slides.find((s) => s.slideNumber === slideNumber);
  return {
    currentSlide: lecture.currentSlide,
    joined,
    active,
    slides,
    slide: summary
      ? {
          slideNumber,
          wholeSlide: summary.wholeSlide,
          grid: binMarks(
            points.flatMap((p) => (p.x === null || p.y === null ? [] : [{ x: p.x, y: p.y, participantId: p.participantId }])),
            gridSize,
          ),
        }
      : null,
  };
}

/**
 * Sets the slide the teacher is presenting (null stops live mode).
 * Returns false if the lecture isn't this teacher's or the slide doesn't exist.
 */
export async function setLiveSlide(
  client: PrismaClient,
  teacherId: string,
  lectureId: string,
  slide: number | null,
): Promise<boolean> {
  const { count } = await client.lecture.updateMany({
    where: { id: lectureId, teacherId, ...(slide === null ? {} : { pageCount: { gte: slide } }) },
    data: { currentSlide: slide },
  });
  return count > 0;
}

/**
 * Marks the participant as seen, at most once a minute, so the live poll
 * doesn't write on every request. Feeds the "active students" count.
 * Returns whether it wrote.
 */
export async function touchParticipant(client: PrismaClient, participantId: string): Promise<boolean> {
  const count = await client.$executeRaw`
    UPDATE "Participant" SET "lastSeenAt" = now()
    WHERE "id" = ${participantId}::uuid AND "lastSeenAt" < now() - interval '60 seconds'`;
  return count > 0;
}

const MAX_REMEMBERED = 5000;
/** When this server instance last wrote each participant's `lastSeenAt`, oldest first. */
const touchedAt = new Map<string, number>();

/** touchParticipant for the live poll: skips the query while this instance's own last write is under a minute old. */
export async function touchFromPoll(client: PrismaClient, participantId: string): Promise<void> {
  const now = Date.now();
  if (now - (touchedAt.get(participantId) ?? 0) < 60_000) return;
  // Only a write counts: after a touch that changed nothing, the row could be
  // almost a minute old already, and waiting another would drop an active student.
  if (!(await touchParticipant(client, participantId))) return;
  touchedAt.delete(participantId);
  touchedAt.set(participantId, now);
  if (touchedAt.size > MAX_REMEMBERED) touchedAt.delete(touchedAt.keys().next().value!);
}
