// Confusion marks: the rules for adding and removing them.
//
// Every function takes the database client and the caller's ids explicitly
// (no cookies, no `server-only`), so the same code runs in route handlers and
// in the database tests. Routes resolve the participant from the signed cookie
// and then call these.
import { z } from "zod";
import type { PrismaClient } from "@/lib/generated/prisma/client";
import { MAX_REGION_MARKS } from "@/lib/mark-rules";

export { MAX_REGION_MARKS };

const coordinate = z.number().min(0).max(1);

/** A region mark has a point; a whole-slide mark has none. */
export const MarkInput = z.union([
  z.object({ slideId: z.uuid(), wholeSlide: z.literal(true) }),
  z.object({ slideId: z.uuid(), x: coordinate, y: coordinate }),
]);
export type MarkInput = z.infer<typeof MarkInput>;

export interface Mark {
  id: string;
  slideId: string;
  x: number | null;
  y: number | null;
  wholeSlide: boolean;
}

const markSelect = { id: true, slideId: true, x: true, y: true, wholeSlide: true } as const;

export type AddMarkResult =
  | { mark: Mark }
  | { error: "slide_not_found" | "limit_reached" | "already_marked" };

/**
 * Adds a mark for this participant on a slide of their lecture.
 *
 * The participant's row is locked first (`FOR UPDATE`), so two quick taps are
 * counted one after the other and can't both slip under the cap.
 * A slide from another lecture is simply not found.
 */
export async function addMark(
  client: PrismaClient,
  participantId: string,
  lectureId: string,
  input: MarkInput,
): Promise<AddMarkResult> {
  const wholeSlide = "wholeSlide" in input;
  return client.$transaction(async (tx) => {
    const locked = await tx.$queryRaw<{ id: string }[]>`
      SELECT "id" FROM "Participant"
      WHERE "id" = ${participantId}::uuid AND "lectureId" = ${lectureId}::uuid
      FOR UPDATE`;
    const slide = locked.length
      ? await tx.slide.findFirst({ where: { id: input.slideId, lectureId }, select: { id: true } })
      : null;
    if (!slide) return { error: "slide_not_found" as const };

    const existing = await tx.confusionMark.count({
      where: { slideId: slide.id, participantId, wholeSlide },
    });
    if (wholeSlide && existing > 0) return { error: "already_marked" as const };
    if (!wholeSlide && existing >= MAX_REGION_MARKS) return { error: "limit_reached" as const };

    const mark = await tx.confusionMark.create({
      data: wholeSlide
        ? { slideId: slide.id, participantId, wholeSlide: true }
        : { slideId: slide.id, participantId, x: input.x, y: input.y },
      select: markSelect,
    });
    return { mark };
  });
}

/** Removes one of this participant's own marks. False if it isn't theirs. */
export async function removeMark(client: PrismaClient, participantId: string, markId: string): Promise<boolean> {
  const { count } = await client.confusionMark.deleteMany({ where: { id: markId, participantId } });
  return count > 0;
}

/** This participant's marks, so the student view can restore them on reload. */
export function listMarks(client: PrismaClient, participantId: string): Promise<Mark[]> {
  return client.confusionMark.findMany({
    where: { participantId },
    orderBy: { createdAt: "asc" },
    select: markSelect,
  });
}

export const MARK_ERRORS: Record<Exclude<AddMarkResult, { mark: Mark }>["error"], { status: number; message: string }> = {
  slide_not_found: { status: 404, message: "That slide isn't part of this lecture." },
  limit_reached: {
    status: 409,
    message: `You can mark up to ${MAX_REGION_MARKS} spots on a slide. Tap one of your dots to remove it.`,
  },
  already_marked: { status: 409, message: "You already marked this whole slide." },
};
