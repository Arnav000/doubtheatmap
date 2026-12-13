// Phase 6: what students do with approved explanations, and the teacher's
// study settings. Like lib/review.ts, every function takes the database client
// explicitly, so routes and database tests run the same code.
//
// Published = approved explanation + the teacher's transfer question (D-045).
// In a holdout lecture each student is in the treatment or control arm per
// region (lib/pilot.ts); otherwise everyone is in arm "open" and sees it all.
import { z } from "zod";
import type { PrismaClient } from "@/lib/generated/prisma/client";
import { QuizFields } from "@/lib/review";
import { armFor, latestPerRegion } from "@/lib/pilot";
import type { Arm, PublishedRegion, StudentPanel } from "@/lib/study-types";

type Db = PrismaClient;
type Tx = Parameters<Parameters<PrismaClient["$transaction"]>[0]>[0];
type Client = Db | Tx;

export type StudyResult<T> = { ok: true; value: T } | { ok: false; status: 400 | 404 | 409; error: string };
const fail = (status: 400 | 404 | 409, error: string) => ({ ok: false, status, error }) as const;

export const StudentAction = z.discriminatedUnion("action", [
  z.object({ action: z.literal("open") }),
  z.object({
    action: z.literal("answer"),
    quizItemId: z.uuid(),
    chosenIndex: z.number().int().min(0).max(3),
  }),
  z.object({ action: z.literal("vote"), helpful: z.boolean() }),
  z.object({ action: z.literal("still_confused") }),
]);
export type StudentAction = z.infer<typeof StudentAction>;

interface Published extends PublishedRegion {
  hotspotId: string;
}

/**
 * The lecture's published explanations, one per region (the latest). Approved is
 * enough; in a study the teacher's check question is required too, since it is
 * the outcome being measured (D-045).
 */
export async function listPublished(db: Client, lectureId: string): Promise<Published[]> {
  const rows = await db.$queryRaw<
    {
      id: string;
      hotspotId: string;
      slideNumber: number;
      x: number;
      y: number;
      w: number;
      h: number;
    }[]
  >`
    SELECT e.id, e."hotspotId", s."slideNumber", h.x, h.y, h.w, h.h
    FROM "Explanation" e
    JOIN "Hotspot" h ON h.id = e."hotspotId"
    JOIN "Slide" s ON s.id = h."slideId"
    JOIN "Lecture" l ON l.id = s."lectureId"
    WHERE s."lectureId" = ${lectureId}::uuid
      AND e.status = 'approved'
      AND (NOT l.holdout OR EXISTS (
        SELECT 1 FROM "QuizItem" q
        WHERE q."explanationId" = e.id AND q.source = 'teacher_transfer' AND q.status = 'approved'))
    ORDER BY e."createdAt" DESC, e.id`;
  return latestPerRegion(
    rows.map(({ id, hotspotId, slideNumber, x, y, w, h }) => ({
      id,
      hotspotId,
      slideNumber,
      bbox: { x, y, w, h },
    })),
  );
}

async function findPublished(db: Client, lectureId: string, explanationId: string) {
  return (await listPublished(db, lectureId)).find((p) => p.id === explanationId) ?? null;
}

/** Opens a published explanation: logs the view (in every arm) and returns what this student may see. */
export async function openExplanation(
  db: Db,
  participantId: string,
  lectureId: string,
  explanationId: string,
): Promise<StudyResult<StudentPanel>> {
  const published = await findPublished(db, lectureId, explanationId);
  if (!published) return fail(404, "Explanation not found.");
  const lecture = await db.lecture.findUniqueOrThrow({
    where: { id: lectureId },
    select: { holdout: true },
  });
  const arm: Arm = lecture.holdout ? armFor(participantId, published.hotspotId) : "open";
  // The first open fixes the arm; the holdout switch is locked from then on.
  await db.explanationView.createMany({
    data: [{ participantId, explanationId, arm }],
    skipDuplicates: true,
  });
  return { ok: true, value: await panel(db, participantId, explanationId) };
}

/** One answer per question. A check question, when there is one, is answered before the AI's (D-046). */
export async function answerQuestion(
  db: Db,
  participantId: string,
  lectureId: string,
  explanationId: string,
  quizItemId: string,
  chosenIndex: number,
): Promise<StudyResult<StudentPanel>> {
  if (!(await findPublished(db, lectureId, explanationId))) return fail(404, "Explanation not found.");
  return db.$transaction(async (tx) => {
    // Locking the view serialises one student's answers to this explanation.
    const [view] = await tx.$queryRaw<{ arm: Arm }[]>`
      SELECT arm::text AS arm FROM "ExplanationView"
      WHERE "participantId" = ${participantId}::uuid AND "explanationId" = ${explanationId}::uuid
      FOR UPDATE`;
    if (!view) return fail(409, "Open the explanation first.");
    const items = await tx.quizItem.findMany({
      where: { explanationId },
      select: { id: true, source: true, answerIndex: true },
    });
    const item = items.find((q) => q.id === quizItemId);
    if (!item) return fail(404, "Question not found.");
    if (item.source === "ai") {
      const transfer = items.find((q) => q.source === "teacher_transfer");
      const answered =
        !transfer ||
        (await tx.quizAttempt.count({
          where: { participantId, quizItemId: transfer.id },
        })) > 0;
      if (!answered) return fail(409, "Answer the first question before these.");
    }
    const { count } = await tx.quizAttempt.createMany({
      data: [
        {
          participantId,
          quizItemId,
          chosenIndex,
          correct: chosenIndex === item.answerIndex,
          arm: view.arm,
        },
      ],
      skipDuplicates: true,
    });
    if (count === 0) return fail(409, "You've already answered this question.");
    return {
      ok: true,
      value: await panel(tx, participantId, explanationId),
    } as const;
  });
}

/** Helpful or not. Only students who were shown the explanation can vote; they can change it. */
export async function voteHelpful(
  db: Db,
  participantId: string,
  lectureId: string,
  explanationId: string,
  helpful: boolean,
): Promise<StudyResult<StudentPanel>> {
  if (!(await findPublished(db, lectureId, explanationId))) return fail(404, "Explanation not found.");
  const view = await viewOf(db, participantId, explanationId);
  if (!view) return fail(409, "Open the explanation first.");
  if (view.arm === "control") return fail(409, "There's no explanation to rate here.");
  await db.helpfulVote.upsert({
    where: { participantId_explanationId: { participantId, explanationId } },
    create: { participantId, explanationId, helpful },
    update: { helpful },
  });
  return { ok: true, value: await panel(db, participantId, explanationId) };
}

/** "Still confused", in any arm. Saying it twice changes nothing. */
export async function markStillConfused(
  db: Db,
  participantId: string,
  lectureId: string,
  explanationId: string,
): Promise<StudyResult<StudentPanel>> {
  if (!(await findPublished(db, lectureId, explanationId))) return fail(404, "Explanation not found.");
  const view = await viewOf(db, participantId, explanationId);
  if (!view) return fail(409, "Open the explanation first.");
  await db.stillConfused.createMany({
    data: [{ participantId, explanationId, arm: view.arm }],
    skipDuplicates: true,
  });
  return { ok: true, value: await panel(db, participantId, explanationId) };
}

export async function studentAction(
  db: Db,
  participantId: string,
  lectureId: string,
  explanationId: string,
  input: StudentAction,
): Promise<StudyResult<StudentPanel>> {
  switch (input.action) {
    case "open":
      return openExplanation(db, participantId, lectureId, explanationId);
    case "answer":
      return answerQuestion(db, participantId, lectureId, explanationId, input.quizItemId, input.chosenIndex);
    case "vote":
      return voteHelpful(db, participantId, lectureId, explanationId, input.helpful);
    case "still_confused":
      return markStillConfused(db, participantId, lectureId, explanationId);
  }
}

const viewOf = (db: Client, participantId: string, explanationId: string) =>
  db.explanationView.findUnique({
    where: { participantId_explanationId: { participantId, explanationId } },
    select: { arm: true },
  });

/** What one student sees. Built only after their view exists, from their logged arm. */
async function panel(db: Client, participantId: string, explanationId: string): Promise<StudentPanel> {
  // Sequential, not Promise.all: inside a transaction they share one connection.
  const view = await db.explanationView.findUniqueOrThrow({
    where: { participantId_explanationId: { participantId, explanationId } },
    select: { arm: true },
  });
  const explanation = await db.explanation.findUniqueOrThrow({
    where: { id: explanationId },
    select: { text: true },
  });
  const items = await db.quizItem.findMany({
    where: { explanationId },
    orderBy: { position: "asc" },
    select: {
      id: true,
      source: true,
      question: true,
      options: true,
      answerIndex: true,
      rationale: true,
      attempts: {
        where: { participantId },
        select: { chosenIndex: true, correct: true },
      },
    },
  });
  const vote = await db.helpfulVote.findUnique({
    where: { participantId_explanationId: { participantId, explanationId } },
    select: { helpful: true },
  });
  const confused = await db.stillConfused.findUnique({
    where: { participantId_explanationId: { participantId, explanationId } },
    select: { id: true },
  });
  const seesText = view.arm !== "control";
  const ordered = [...items.filter((q) => q.source === "teacher_transfer"), ...items.filter((q) => q.source === "ai")];
  const transfer = ordered.find((q) => q.source === "teacher_transfer");
  const transferAnswered = !transfer || transfer.attempts.length > 0;
  return {
    id: explanationId,
    arm: view.arm,
    text: seesText ? explanation.text : null,
    questions: ordered.map((q) => {
      const attempt = q.attempts[0];
      // Outside a study a check question can be added after a student answered the AI's.
      const locked = q.source === "ai" && !transferAnswered && !attempt;
      return {
        id: q.id,
        kind: q.source === "teacher_transfer" ? "transfer" : "ai",
        question: locked ? "" : q.question,
        options: locked ? [] : (q.options as string[]),
        locked,
        result: attempt ? { ...attempt, answerIndex: q.answerIndex, rationale: q.rationale } : null,
      };
    }),
    canVote: seesText,
    helpful: seesText ? (vote?.helpful ?? null) : null,
    stillConfused: confused !== null,
  };
}

// ---- Teacher side

/** Turns the study on or off. Locked once any student has opened an explanation in this lecture. */
export async function setHoldout(
  db: Db,
  teacherId: string,
  lectureId: string,
  holdout: boolean,
): Promise<StudyResult<{ holdout: boolean }>> {
  return db.$transaction(async (tx) => {
    const [lecture] = await tx.$queryRaw<{ holdout: boolean }[]>`
      SELECT holdout FROM "Lecture"
      WHERE id = ${lectureId}::uuid AND "teacherId" = ${teacherId}::uuid
      FOR UPDATE`;
    if (!lecture) return fail(404, "Lecture not found.");
    if (lecture.holdout !== holdout && (await lectureHasViews(tx, lectureId))) {
      return fail(409, "Students have already opened explanations, so the study setting can't change now.");
    }
    await tx.lecture.update({ where: { id: lectureId }, data: { holdout } });
    return { ok: true, value: { holdout } } as const;
  });
}

export async function lectureHasViews(db: Client, lectureId: string): Promise<boolean> {
  const [row] = await db.$queryRaw<{ any: boolean }[]>`
    SELECT EXISTS (
      SELECT 1 FROM "ExplanationView" v
      JOIN "Explanation" e ON e.id = v."explanationId"
      JOIN "Hotspot" h ON h.id = e."hotspotId"
      JOIN "Slide" s ON s.id = h."slideId"
      WHERE s."lectureId" = ${lectureId}::uuid) AS any`;
  return row.any;
}

export const TransferInput = QuizFields;
export type TransferInput = z.infer<typeof TransferInput>;

/**
 * Writes the teacher's transfer question for an approved explanation: the
 * primary outcome of the pilot. Locked once any student has answered it.
 */
export async function setTransferQuestion(
  db: Db,
  teacherId: string,
  explanationId: string,
  input: TransferInput,
): Promise<StudyResult<{ id: string }>> {
  return db.$transaction(async (tx) => {
    const [row] = await tx.$queryRaw<{ status: string }[]>`
      SELECT e.status::text AS status
      FROM "Explanation" e
      JOIN "Hotspot" h ON h.id = e."hotspotId"
      JOIN "Slide" s ON s.id = h."slideId"
      JOIN "Lecture" l ON l.id = s."lectureId"
      WHERE e.id = ${explanationId}::uuid AND l."teacherId" = ${teacherId}::uuid
      FOR UPDATE OF e`;
    if (!row) return fail(404, "Explanation not found.");
    if (row.status !== "approved") return fail(409, "Approve the explanation before adding its question.");
    const fields = {
      question: input.question,
      options: input.options,
      answerIndex: input.answerIndex,
      rationale: input.rationale,
    };
    const existing = await tx.quizItem.findFirst({
      where: { explanationId, source: "teacher_transfer" },
      select: { id: true, _count: { select: { attempts: true } } },
    });
    if (existing) {
      if (existing._count.attempts > 0) {
        return fail(409, "Students have answered this question, so it can't change now.");
      }
      await tx.quizItem.update({ where: { id: existing.id }, data: fields });
      return { ok: true, value: { id: existing.id } } as const;
    }
    const created = await tx.quizItem.create({
      data: {
        explanationId,
        position: 2,
        source: "teacher_transfer",
        status: "approved",
        ...fields,
      },
      select: { id: true },
    });
    return { ok: true, value: created } as const;
  });
}
