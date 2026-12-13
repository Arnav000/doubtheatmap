// Database tests for teacher review: transitions, ownership, edits and the
// one-approved-per-hotspot rule. Skipped when TEST_DATABASE_URL isn't set.
import { PrismaPg } from "@prisma/adapter-pg";
import { afterAll, beforeEach, describe, expect, it } from "vitest";
import { PrismaClient } from "@/lib/generated/prisma/client";
import { reviewExplanation, type ReviewInput } from "@/lib/review";

const url = process.env.TEST_DATABASE_URL;
const concurrent = process.env.TEST_DB_CONCURRENT === "1";

describe.skipIf(!url)("teacher review (database)", () => {
  const db = new PrismaClient({ adapter: new PrismaPg({ connectionString: url ?? "" }) });
  afterAll(() => db.$disconnect());

  let teacherId: string;
  let otherTeacherId: string;
  let hotspotId: string;

  async function draft(status: "draft" | "failed" = "draft") {
    const job = await db.generationJob.create({
      data: {
        hotspotId,
        contextMode: "crop_full",
        model: "m",
        promptVersion: "explain_v1",
        cacheKey: crypto.randomUUID(),
        status: "done",
      },
      select: { id: true },
    });
    const failed = status === "failed";
    return db.explanation.create({
      data: {
        hotspotId,
        jobId: job.id,
        contextMode: "crop_full",
        model: "m",
        promptVersion: "explain_v1",
        status,
        regionSummary: failed ? null : "Region",
        likelyConfusion: failed ? null : "Confusion",
        text: failed ? null : "The model's explanation.",
        confidence: failed ? null : "high",
        rawOutput: "{}",
        tokensIn: 1,
        tokensOut: 1,
        costUsd: "0.000001",
        latencyMs: 1,
        quizItems: failed
          ? undefined
          : {
              create: [0, 1].map((position) => ({
                position,
                question: `Question ${position}`,
                options: ["A", "B", "C", "D"],
                answerIndex: 0,
                rationale: "Because.",
              })),
            },
      },
      select: { id: true, quizItems: { orderBy: { position: "asc" }, select: { id: true } } },
    });
  }

  beforeEach(async () => {
    await db.$executeRawUnsafe('TRUNCATE "Teacher", "RateLimitBucket" CASCADE');
    const [t, o] = await Promise.all([
      db.teacher.create({ data: { name: "T", email: "t@example.test", passwordHash: "x" }, select: { id: true } }),
      db.teacher.create({ data: { name: "O", email: "o@example.test", passwordHash: "x" }, select: { id: true } }),
    ]);
    teacherId = t.id;
    otherTeacherId = o.id;
    const lecture = await db.lecture.create({
      data: {
        teacherId,
        name: "L",
        topic: "T",
        joinCode: `R${Math.random().toString(36).slice(2, 7).toUpperCase()}`,
        pdfUrl: `https://example.test/${crypto.randomUUID()}.pdf`,
        pageCount: 1,
        slides: { create: [{ slideNumber: 1, imageUrl: "https://x/1.jpg" }] },
      },
      select: { slides: { select: { id: true } } },
    });
    const hotspot = await db.hotspot.create({
      data: {
        slideId: lecture.slides[0].id,
        x: 0.25,
        y: 0.25,
        w: 0.25,
        h: 0.25,
        markCount: 3,
        uniqueStudents: 3,
        activeStudents: 10,
        gridSize: 8,
      },
      select: { id: true },
    });
    hotspotId = hotspot.id;
  });

  const statusOf = async (id: string) => {
    const e = await db.explanation.findUniqueOrThrow({
      where: { id },
      select: { status: true, quizItems: { select: { status: true } } },
    });
    return [e.status, ...e.quizItems.map((q) => q.status)];
  };

  it("approves and rejects, with every action logged, and allows re-review", async () => {
    const e = await draft();
    expect(await reviewExplanation(db, teacherId, e.id, { action: "approve" })).toEqual({ ok: true, status: "approved" });
    expect(await statusOf(e.id)).toEqual(["approved", "approved", "approved"]);
    expect(await reviewExplanation(db, teacherId, e.id, { action: "approve" })).toMatchObject({ status: 409 });

    expect(await reviewExplanation(db, teacherId, e.id, { action: "reject", reason: "too_vague" })).toMatchObject({
      ok: true,
      status: "rejected",
    });
    expect(await statusOf(e.id)).toEqual(["rejected", "rejected", "rejected"]);
    expect(await reviewExplanation(db, teacherId, e.id, { action: "approve" })).toMatchObject({ ok: true });

    const actions = await db.reviewAction.findMany({
      orderBy: { createdAt: "asc" },
      select: { action: true, rejectReason: true },
    });
    expect(actions).toEqual([
      { action: "approve", rejectReason: null },
      { action: "reject", rejectReason: "too_vague" },
      { action: "approve", rejectReason: null },
    ]);
  });

  it("hides other teachers' drafts and refuses to review failed ones", async () => {
    const e = await draft();
    expect(await reviewExplanation(db, otherTeacherId, e.id, { action: "approve" })).toMatchObject({ status: 404 });
    expect(await reviewExplanation(db, teacherId, crypto.randomUUID(), { action: "approve" })).toMatchObject({
      status: 404,
    });
    const failed = await draft("failed");
    expect(await reviewExplanation(db, teacherId, failed.id, { action: "approve" })).toMatchObject({
      status: 409,
      error: expect.stringMatching(/Regenerate/),
    });
    expect(await db.reviewAction.count()).toBe(0);
  });

  it("records edits against the model's original text, however many times it's edited", async () => {
    const e = await draft();
    const [q1, q2] = e.quizItems;
    const quiz = (q1Question: string) => [
      { id: q1.id, question: q1Question, options: ["A", "B", "C", "D"], answerIndex: 1, rationale: "Because." },
      { id: q2.id, question: "Question 1", options: ["A", "B", "C", "D"], answerIndex: 0, rationale: "Because." },
    ];
    const edit = (text: string, q1Question: string): ReviewInput => ({ action: "edit_approve", text, quiz: quiz(q1Question) });

    expect(await reviewExplanation(db, teacherId, e.id, edit("The teacher's explanation.", "Better question"))).toMatchObject({
      ok: true,
      status: "approved",
    });
    expect(await reviewExplanation(db, teacherId, e.id, edit("The teacher's second go.", "Better question"))).toMatchObject({
      ok: true,
    });

    const saved = await db.explanation.findUniqueOrThrow({
      where: { id: e.id },
      select: { text: true, quizItems: { orderBy: { position: "asc" }, select: { question: true, answerIndex: true } } },
    });
    expect(saved.text).toBe("The teacher's second go.");
    expect(saved.quizItems).toEqual([
      { question: "Better question", answerIndex: 1 },
      { question: "Question 1", answerIndex: 0 },
    ]);

    const edits = await db.reviewAction.findMany({
      where: { explanationId: e.id },
      orderBy: { createdAt: "asc" },
      select: { beforeText: true, afterText: true, editDistance: true },
    });
    expect(edits.map((r) => r.beforeText)).toEqual(["The model's explanation.", "The model's explanation."]);
    expect(edits[1].afterText).toBe("The teacher's second go.");
    expect(edits[1].editDistance).toBeGreaterThan(0);
    expect(edits[1].editDistance).toBeLessThanOrEqual(1);
    // Only the changed quiz item is logged; the unchanged one isn't.
    expect(await db.reviewAction.count({ where: { quizItemId: q1.id } })).toBe(1);
    expect(await db.reviewAction.count({ where: { quizItemId: q2.id } })).toBe(0);
  });

  it("refuses quiz ids from another draft", async () => {
    const e = await draft();
    const other = await draft();
    const result = await reviewExplanation(db, teacherId, e.id, {
      action: "edit_approve",
      text: "Edited.",
      quiz: other.quizItems.map((q) => ({ id: q.id, question: "Q", options: ["A", "B", "C", "D"], answerIndex: 0, rationale: "R" })),
    });
    expect(result).toMatchObject({ status: 400 });
    expect(await statusOf(e.id)).toEqual(["draft", "draft", "draft"]);
    expect(await db.reviewAction.count()).toBe(0);
  });

  it("allows one approved draft per hotspot", async () => {
    const a = await draft();
    const b = await draft();
    expect(await reviewExplanation(db, teacherId, a.id, { action: "approve" })).toMatchObject({ ok: true });
    expect(await reviewExplanation(db, teacherId, b.id, { action: "approve" })).toMatchObject({
      status: 409,
      error: expect.stringMatching(/already approved/),
    });
    expect(await statusOf(b.id)).toEqual(["draft", "draft", "draft"]);
    expect(await db.reviewAction.count({ where: { explanationId: b.id } })).toBe(0);
  });

  it.skipIf(!concurrent)("lets exactly one of two simultaneous approvals win", async () => {
    const a = await draft();
    const b = await draft();
    const results = await Promise.all([
      reviewExplanation(db, teacherId, a.id, { action: "approve" }),
      reviewExplanation(db, teacherId, b.id, { action: "approve" }),
    ]);
    expect(results.filter((r) => r.ok)).toHaveLength(1);
    expect(results.filter((r) => !r.ok && r.status === 409)).toHaveLength(1);
  });
});
