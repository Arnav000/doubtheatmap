// Teacher review of AI explanation drafts: approve, edit then approve, reject.
//
// Like lib/marks.ts, these take the database client and the teacher's id
// explicitly, so routes and database tests run the same code. Regenerating
// is a generation job and lives in the AI service.
import { z } from "zod";
import { Prisma, type PrismaClient } from "@/lib/generated/prisma/client";
import { normalisedEditDistance } from "@/lib/edit-distance";
import { MAX_EXPLANATION_WORDS, REJECT_REASONS, wordCount } from "@/lib/explanations";
import { sameRegion } from "@/lib/pilot";


const nonEmpty = (what: string) => z.string().trim().min(1, `${what} can't be empty.`);
const normalise = (option: string) => option.split(/\s+/).filter(Boolean).join(" ").toLowerCase();

const quizShape = {
  question: nonEmpty("A question"),
  options: z.array(nonEmpty("An option")).length(4, "Each question needs exactly 4 options."),
  answerIndex: z.number().int().min(0).max(3),
  rationale: nonEmpty("A rationale"),
};
const distinctOptions = [
  (q: { options: string[] }) => new Set(q.options.map(normalise)).size === 4,
  "A question's options must all be different.",
] as const;

/** One multiple-choice question; also the teacher's transfer question (lib/study.ts). */
export const QuizFields = z.object(quizShape).refine(...distinctOptions);
const QuizEdit = z.object({ id: z.uuid(), ...quizShape }).refine(...distinctOptions);
export type QuizEdit = z.infer<typeof QuizEdit>;

export const ReviewInput = z.discriminatedUnion("action", [
  z.object({ action: z.literal("approve") }),
  z.object({ action: z.literal("reject"), reason: z.enum(REJECT_REASONS) }),
  z.object({
    action: z.literal("edit_approve"),
    text: nonEmpty("The explanation").refine(
      (t) => wordCount(t) <= MAX_EXPLANATION_WORDS,
      `The explanation can be at most ${MAX_EXPLANATION_WORDS} words.`,
    ),
    quiz: z.array(QuizEdit).length(2, "There must be exactly 2 quiz questions."),
  }),
]);
export type ReviewInput = z.infer<typeof ReviewInput>;

export type ReviewResult =
  | { ok: true; status: "approved" | "rejected" }
  | { ok: false; status: 404 | 409 | 400; error: string };

/** A quiz item as one string, so edits to it get one edit distance. `*` marks the answer. */
export function quizText(q: { question: string; options: string[]; answerIndex: number; rationale: string }) {
  const options = q.options.map((o, i) => `${i === q.answerIndex ? "*" : "-"} ${o}`);
  return [q.question, ...options, q.rationale].join("\n");
}

// Which statuses each action may start from. Failed drafts can only be regenerated.
const FROM: Record<ReviewInput["action"], string[]> = {
  approve: ["draft", "rejected"],
  edit_approve: ["draft", "rejected", "approved"],
  reject: ["draft", "approved"],
};

/**
 * Applies one review action. The explanation row is locked (with an ownership
 * join) before anything is read, so two tabs can't interleave edits, and the
 * explanation, its quiz items and the ReviewAction rows change in one transaction.
 *
 * `beforeText` of an edit is always the AI's original text, so `editDistance`
 * measures how far the approved text is from what the model wrote, however
 * many times it was edited.
 */
export async function reviewExplanation(
  db: PrismaClient,
  teacherId: string,
  explanationId: string,
  input: ReviewInput,
): Promise<ReviewResult> {
  try {
    return await db.$transaction(async (tx) => {
      const [row] = await tx.$queryRaw<(StudyRow & { status: string; text: string | null; holdout: boolean })[]>`
        SELECT e.status::text AS status, e.text, l.holdout, h."slideId", h.x, h.y, h.w, h.h,
          EXISTS (SELECT 1 FROM "ExplanationView" v WHERE v."explanationId" = e.id) AS viewed
        FROM "Explanation" e
        JOIN "Hotspot" h ON h.id = e."hotspotId"
        JOIN "Slide" s ON s.id = h."slideId"
        JOIN "Lecture" l ON l.id = s."lectureId"
        WHERE e.id = ${explanationId}::uuid AND l."teacherId" = ${teacherId}::uuid
        FOR UPDATE OF e`;
      if (!row) return { ok: false, status: 404, error: "Draft not found." } as const;
      if (!FROM[input.action].includes(row.status)) {
        return { ok: false, status: 409, error: conflictMessage(input.action, row.status) } as const;
      }
      const frozen = row.holdout && (await studyFreeze(tx, explanationId, row, input.action));
      if (frozen) return { ok: false, status: 409, error: frozen } as const;

      const status = input.action === "reject" ? "rejected" : "approved";
      if (input.action === "edit_approve") {
        await applyEdit(tx, teacherId, explanationId, row.text ?? "", input);
      } else {
        await tx.reviewAction.create({
          data: {
            teacherId,
            explanationId,
            action: input.action,
            rejectReason: input.action === "reject" ? input.reason : null,
          },
        });
      }
      await tx.explanation.update({ where: { id: explanationId }, data: { status } });
      await tx.quizItem.updateMany({ where: { explanationId }, data: { status } });
      return { ok: true, status } as const;
    });
  } catch (error) {
    if (error instanceof ReviewInputError) return { ok: false, status: 400, error: error.message };
    // The partial unique index: another draft of this hotspot is already approved.
    if (error instanceof Prisma.PrismaClientKnownRequestError && error.code === "P2002") {
      return {
        ok: false,
        status: 409,
        error: "Another draft for this hotspot is already approved. Reject that one first.",
      };
    }
    throw error;
  }
}

function conflictMessage(action: ReviewInput["action"], status: string): string {
  if (status === "failed") return "This draft failed to generate. Regenerate it instead.";
  if (action === "approve" && status === "approved") return "This draft is already approved.";
  if (action === "reject" && status === "rejected") return "This draft is already rejected.";
  return "This draft changed. Reload and try again.";
}

type Tx = Parameters<Parameters<PrismaClient["$transaction"]>[0]>[0];

async function applyEdit(
  tx: Tx,
  teacherId: string,
  explanationId: string,
  currentText: string,
  input: Extract<ReviewInput, { action: "edit_approve" }>,
) {
  // The AI's two questions only; the teacher's transfer question is edited in lib/study.ts.
  const items = await tx.quizItem.findMany({
    where: { explanationId, source: "ai" },
    select: { id: true, question: true, options: true, answerIndex: true, rationale: true },
  });
  const byId = new Map(items.map((q) => [q.id, q]));
  if (input.quiz.some((q) => !byId.has(q.id)) || new Set(input.quiz.map((q) => q.id)).size !== items.length) {
    throw new ReviewInputError("The quiz questions don't match this draft. Reload and try again.");
  }

  // The AI's original text: the first edit's "before", or the current text if never edited.
  const original = async (where: Prisma.ReviewActionWhereInput, current: string) =>
    (
      await tx.reviewAction.findFirst({
        where: { ...where, action: "edit_approve" },
        orderBy: { createdAt: "asc" },
        select: { beforeText: true },
      })
    )?.beforeText ?? current;

  const before = await original({ explanationId }, currentText);
  await tx.reviewAction.create({
    data: {
      teacherId,
      explanationId,
      action: "edit_approve",
      beforeText: before,
      afterText: input.text,
      editDistance: normalisedEditDistance(before, input.text),
    },
  });
  await tx.explanation.update({ where: { id: explanationId }, data: { text: input.text } });

  for (const edit of input.quiz) {
    const current = byId.get(edit.id)!;
    const currentText = quizText({ ...current, options: current.options as string[] });
    const afterText = quizText(edit);
    if (afterText === currentText) continue;
    const beforeText = await original({ quizItemId: edit.id }, currentText);
    await tx.reviewAction.create({
      data: {
        teacherId,
        quizItemId: edit.id,
        action: "edit_approve",
        beforeText,
        afterText,
        editDistance: normalisedEditDistance(beforeText, afterText),
      },
    });
    await tx.quizItem.update({
      where: { id: edit.id },
      data: {
        question: edit.question,
        options: edit.options,
        answerIndex: edit.answerIndex,
        rationale: edit.rationale,
      },
    });
  }
}

type StudyRow = { slideId: string; x: number; y: number; w: number; h: number; viewed: boolean };

/**
 * In a holdout lecture, what students saw must not change under them (D-047):
 * an explanation students have opened can't be edited, and no other draft of
 * the same region can be approved once one of its explanations was opened,
 * since a new snapshot would put students in a new arm. Rejecting stays
 * allowed: the teacher can always withdraw an explanation.
 */
async function studyFreeze(
  tx: Tx,
  explanationId: string,
  row: StudyRow,
  action: ReviewInput["action"],
): Promise<string | null> {
  if (action === "reject") return null;
  if (action === "edit_approve" && row.viewed) {
    return "Students in the study have opened this explanation, so it can't be edited. Reject it to withdraw it.";
  }
  const others = await tx.$queryRaw<{ x: number; y: number; w: number; h: number }[]>`
    SELECT h.x, h.y, h.w, h.h
    FROM "Explanation" e
    JOIN "Hotspot" h ON h.id = e."hotspotId"
    WHERE h."slideId" = ${row.slideId}::uuid AND e.id <> ${explanationId}::uuid
      AND EXISTS (SELECT 1 FROM "ExplanationView" v WHERE v."explanationId" = e.id)`;
  if (others.some((o) => sameRegion(o, row))) {
    return "Students in the study have already opened another explanation of this region, so a new one can't be approved.";
  }
  return null;
}

/** Thrown inside the transaction (so it rolls back) for input that only the database can check. */
export class ReviewInputError extends Error {}
