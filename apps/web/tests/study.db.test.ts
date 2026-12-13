// Database tests for the pilot: publishing, arms, what each arm is sent,
// answer rules, and the locks that keep a running study stable. Skipped when
// TEST_DATABASE_URL isn't set.
import { PrismaPg } from "@prisma/adapter-pg";
import { afterAll, beforeEach, describe, expect, it } from "vitest";
import { PrismaClient } from "@/lib/generated/prisma/client";
import { reviewExplanation } from "@/lib/review";
import { listPublished, setHoldout, setTransferQuestion, studentAction, type StudentAction } from "@/lib/study";

const url = process.env.TEST_DATABASE_URL;

// From the vectors in tests/pilot.test.ts: for HOTSPOT, participant 1 is in
// treatment and participant 3 in control.
const HOTSPOT = "00000000-0000-4000-8000-0000000000a1";
const TREATED = "00000000-0000-4000-8000-000000000001";
const CONTROL = "00000000-0000-4000-8000-000000000003";

const transfer = {
  question: "Which way does the transfer question go?",
  options: ["North", "South", "East", "West"],
  answerIndex: 2,
  rationale: "TRANSFER-RATIONALE",
};

describe.skipIf(!url)("pilot (database)", () => {
  const db = new PrismaClient({
    adapter: new PrismaPg({ connectionString: url ?? "" }),
  });
  afterAll(() => db.$disconnect());

  let teacherId: string;
  let otherTeacherId: string;
  let lectureId: string;
  let slideId: string;

  async function explanation(hotspotId: string, status: "draft" | "approved" = "approved") {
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
    return db.explanation.create({
      data: {
        hotspotId,
        jobId: job.id,
        contextMode: "crop_full",
        model: "m",
        promptVersion: "explain_v1",
        status,
        regionSummary: "Region",
        likelyConfusion: "Confusion",
        text: "SECRET-EXPLANATION-TEXT",
        confidence: "high",
        rawOutput: "{}",
        tokensIn: 1,
        tokensOut: 1,
        costUsd: "0.000001",
        latencyMs: 1,
        quizItems: {
          create: [0, 1].map((position) => ({
            position,
            status,
            question: `AI question ${position}`,
            options: ["A", "B", "C", "D"],
            answerIndex: 1,
            rationale: "AI-RATIONALE",
          })),
        },
      },
      select: {
        id: true,
        quizItems: { orderBy: { position: "asc" }, select: { id: true } },
      },
    });
  }

  async function hotspot(box = { x: 0.25, y: 0.25, w: 0.25, h: 0.25 }, id?: string) {
    return db.hotspot.create({
      data: {
        id,
        slideId,
        ...box,
        markCount: 3,
        uniqueStudents: 3,
        activeStudents: 10,
        gridSize: 8,
      },
      select: { id: true },
    });
  }

  /** An approved explanation with its transfer question: published. */
  async function published(hotspotId = HOTSPOT) {
    const e = await explanation(hotspotId);
    const t = await setTransferQuestion(db, teacherId, e.id, transfer);
    if (!t.ok) throw new Error(t.error);
    return {
      id: e.id,
      ai: e.quizItems.map((q) => q.id),
      transferId: t.value.id,
    };
  }

  const act = (participantId: string, explanationId: string, input: StudentAction) =>
    studentAction(db, participantId, lectureId, explanationId, input);

  async function panelOf(participantId: string, explanationId: string, input: StudentAction = { action: "open" }) {
    const r = await act(participantId, explanationId, input);
    if (!r.ok) throw new Error(`${r.status} ${r.error}`);
    return r.value;
  }

  beforeEach(async () => {
    await db.$executeRawUnsafe('TRUNCATE "Teacher", "RateLimitBucket" CASCADE');
    const [t, o] = await Promise.all([
      db.teacher.create({
        data: { name: "T", email: "t@example.test", passwordHash: "x" },
        select: { id: true },
      }),
      db.teacher.create({
        data: { name: "O", email: "o@example.test", passwordHash: "x" },
        select: { id: true },
      }),
    ]);
    teacherId = t.id;
    otherTeacherId = o.id;
    const lecture = await db.lecture.create({
      data: {
        teacherId,
        name: "L",
        topic: "T",
        joinCode: `S${Math.random().toString(36).slice(2, 7).toUpperCase()}`,
        pdfUrl: `https://example.test/${crypto.randomUUID()}.pdf`,
        pageCount: 1,
        holdout: true,
        slides: { create: [{ slideNumber: 1, imageUrl: "https://x/1.jpg" }] },
      },
      select: { id: true, slides: { select: { id: true } } },
    });
    lectureId = lecture.id;
    slideId = lecture.slides[0].id;
    await db.participant.createMany({
      data: [TREATED, CONTROL].map((id) => ({ id, lectureId })),
    });
    await hotspot(undefined, HOTSPOT);
  });

  it("publishes only approved explanations with a transfer question, and lists where, not what", async () => {
    const e = await explanation(HOTSPOT);
    expect(await listPublished(db, lectureId)).toEqual([]);
    expect(await act(TREATED, e.id, { action: "open" })).toMatchObject({
      ok: false,
      status: 404,
    });

    const t = await setTransferQuestion(db, teacherId, e.id, transfer);
    expect(t.ok).toBe(true);
    const list = await listPublished(db, lectureId);
    expect(list).toEqual([
      {
        id: e.id,
        hotspotId: HOTSPOT,
        slideNumber: 1,
        bbox: { x: 0.25, y: 0.25, w: 0.25, h: 0.25 },
      },
    ]);

    // Withdrawn (rejected) explanations disappear.
    await reviewExplanation(db, teacherId, e.id, {
      action: "reject",
      reason: "wrong",
    });
    expect(await listPublished(db, lectureId)).toEqual([]);
  });

  it("sends the explanation to the treatment arm only, and no answers before an attempt", async () => {
    const p = await published();
    const treated = await panelOf(TREATED, p.id);
    const control = await panelOf(CONTROL, p.id);

    expect(treated).toMatchObject({
      arm: "treatment",
      text: "SECRET-EXPLANATION-TEXT",
      canVote: true,
    });
    expect(control).toMatchObject({
      arm: "control",
      text: null,
      canVote: false,
      helpful: null,
    });
    for (const panel of [treated, control]) {
      // Transfer question first; the AI's two are locked and empty until it is answered.
      expect(panel.questions.map((q) => [q.kind, q.locked])).toEqual([
        ["transfer", false],
        ["ai", true],
        ["ai", true],
      ]);
      expect(panel.questions.slice(1).every((q) => q.question === "" && q.options.length === 0)).toBe(true);
      expect(panel.questions.every((q) => q.result === null)).toBe(true);
    }
    const sent = JSON.stringify(control);
    for (const secret of [
      "SECRET-EXPLANATION-TEXT",
      "TRANSFER-RATIONALE",
      "AI-RATIONALE",
      "AI question",
      "answerIndex",
    ]) {
      expect(sent).not.toContain(secret);
    }
    expect(JSON.stringify(treated)).not.toContain("RATIONALE");

    const views = await db.explanationView.findMany({
      orderBy: { arm: "asc" },
      select: { participantId: true, arm: true },
    });
    expect(views).toEqual([
      { participantId: TREATED, arm: "treatment" },
      { participantId: CONTROL, arm: "control" },
    ]);
  });

  it("takes one answer per question, transfer first, and logs the arm", async () => {
    const p = await published();
    expect(
      await act(CONTROL, p.id, {
        action: "answer",
        quizItemId: p.transferId,
        chosenIndex: 2,
      }),
    ).toMatchObject({
      status: 409,
      error: "Open the explanation first.",
    });
    await panelOf(CONTROL, p.id);
    expect(
      await act(CONTROL, p.id, {
        action: "answer",
        quizItemId: p.ai[0],
        chosenIndex: 1,
      }),
    ).toMatchObject({
      status: 409,
    });

    const after = await panelOf(CONTROL, p.id, {
      action: "answer",
      quizItemId: p.transferId,
      chosenIndex: 0,
    });
    expect(after.questions[0].result).toEqual({
      chosenIndex: 0,
      correct: false,
      answerIndex: 2,
      rationale: "TRANSFER-RATIONALE",
    });
    expect(after.questions[1]).toMatchObject({
      locked: false,
      question: "AI question 0",
      result: null,
    });
    expect(
      await act(CONTROL, p.id, {
        action: "answer",
        quizItemId: p.transferId,
        chosenIndex: 2,
      }),
    ).toMatchObject({
      status: 409,
      error: "You've already answered this question.",
    });

    await panelOf(CONTROL, p.id, {
      action: "answer",
      quizItemId: p.ai[0],
      chosenIndex: 1,
    });
    const other = await explanation((await hotspot({ x: 0.7, y: 0.7, w: 0.1, h: 0.1 })).id);
    expect(
      await act(CONTROL, p.id, {
        action: "answer",
        quizItemId: other.quizItems[0].id,
        chosenIndex: 1,
      }),
    ).toMatchObject({ status: 404 });

    const attempts = await db.quizAttempt.findMany({
      orderBy: { createdAt: "asc" },
      select: { quizItemId: true, correct: true, arm: true },
    });
    expect(attempts).toEqual([
      { quizItemId: p.transferId, correct: false, arm: "control" },
      { quizItemId: p.ai[0], correct: true, arm: "control" },
    ]);
  });

  it("lets only students who saw the explanation vote, and records still confused in any arm", async () => {
    const p = await published();
    await panelOf(TREATED, p.id);
    await panelOf(CONTROL, p.id);
    expect(await act(CONTROL, p.id, { action: "vote", helpful: true })).toMatchObject({ status: 409 });
    expect((await panelOf(TREATED, p.id, { action: "vote", helpful: false })).helpful).toBe(false);
    expect((await panelOf(TREATED, p.id, { action: "vote", helpful: true })).helpful).toBe(true);
    expect(await db.helpfulVote.count()).toBe(1);

    expect((await panelOf(CONTROL, p.id, { action: "still_confused" })).stillConfused).toBe(true);
    await panelOf(CONTROL, p.id, { action: "still_confused" });
    expect(await db.stillConfused.findMany({ select: { arm: true } })).toEqual([{ arm: "control" }]);
  });

  it("shows everyone the explanation when the lecture isn't a study", async () => {
    await db.lecture.update({
      where: { id: lectureId },
      data: { holdout: false },
    });
    const p = await published();
    expect(await panelOf(CONTROL, p.id)).toMatchObject({
      arm: "open",
      text: "SECRET-EXPLANATION-TEXT",
      canVote: true,
    });
  });

  it("outside a study, publishes on approval alone; a later check question goes first", async () => {
    await db.lecture.update({ where: { id: lectureId }, data: { holdout: false } });
    const e = await explanation(HOTSPOT);
    expect((await listPublished(db, lectureId)).map((p) => p.id)).toEqual([e.id]);
    const [first, second] = e.quizItems.map((q) => q.id);
    const opened = await panelOf(CONTROL, e.id);
    expect(opened.questions.map((q) => [q.kind, q.locked])).toEqual([
      ["ai", false],
      ["ai", false],
    ]);
    await panelOf(CONTROL, e.id, { action: "answer", quizItemId: first, chosenIndex: 0 });

    const t = await setTransferQuestion(db, teacherId, e.id, transfer);
    if (!t.ok) throw new Error(t.error);
    const later = await panelOf(CONTROL, e.id);
    // The answered AI question stays visible; the unanswered one waits for the check question.
    expect(later.questions.map((q) => [q.kind, q.locked])).toEqual([
      ["transfer", false],
      ["ai", false],
      ["ai", true],
    ]);
    expect(await act(CONTROL, e.id, { action: "answer", quizItemId: second, chosenIndex: 0 })).toMatchObject({
      ok: false,
      status: 409,
    });
  });

  it("locks the study switch once a student has opened an explanation", async () => {
    expect(await setHoldout(db, otherTeacherId, lectureId, false)).toMatchObject({ status: 404 });
    expect(await setHoldout(db, teacherId, lectureId, false)).toEqual({
      ok: true,
      value: { holdout: false },
    });
    expect(await setHoldout(db, teacherId, lectureId, true)).toMatchObject({
      ok: true,
    });
    const p = await published();
    await panelOf(TREATED, p.id);
    expect(await setHoldout(db, teacherId, lectureId, false)).toMatchObject({
      status: 409,
    });
    expect(await setHoldout(db, teacherId, lectureId, true)).toMatchObject({
      ok: true,
    });
  });

  it("locks the transfer question once answered, and needs an approved explanation it owns", async () => {
    const draft = await explanation(HOTSPOT, "draft");
    expect(await setTransferQuestion(db, teacherId, draft.id, transfer)).toMatchObject({ status: 409 });
    expect(await setTransferQuestion(db, otherTeacherId, draft.id, transfer)).toMatchObject({ status: 404 });
    await reviewExplanation(db, teacherId, draft.id, { action: "approve" });

    const first = await setTransferQuestion(db, teacherId, draft.id, transfer);
    const second = await setTransferQuestion(db, teacherId, draft.id, {
      ...transfer,
      question: "Edited?",
    });
    expect(second).toEqual(first);
    const items = await db.quizItem.findMany({
      where: { explanationId: draft.id },
      select: { position: true, source: true },
    });
    expect(items.filter((q) => q.source === "teacher_transfer")).toEqual([{ position: 2, source: "teacher_transfer" }]);

    await panelOf(TREATED, draft.id);
    await panelOf(TREATED, draft.id, {
      action: "answer",
      quizItemId: first.ok ? first.value.id : "",
      chosenIndex: 2,
    });
    expect(await setTransferQuestion(db, teacherId, draft.id, transfer)).toMatchObject({ status: 409 });
  });

  it("freezes what students saw in a study, but always allows withdrawing it", async () => {
    const p = await published();
    const quiz = [0, 1].map((i) => ({
      id: p.ai[i],
      question: `Edited ${i}`,
      options: ["A", "B", "C", "D"],
      answerIndex: 0,
      rationale: "R",
    }));
    // Before anyone opens it, the teacher can still edit (the transfer item is ignored by the edit check).
    expect(
      await reviewExplanation(db, teacherId, p.id, {
        action: "edit_approve",
        text: "Edited text.",
        quiz,
      }),
    ).toEqual({
      ok: true,
      status: "approved",
    });

    await panelOf(TREATED, p.id);
    expect(
      await reviewExplanation(db, teacherId, p.id, {
        action: "edit_approve",
        text: "Again.",
        quiz,
      }),
    ).toMatchObject({
      status: 409,
    });
    expect(
      await reviewExplanation(db, teacherId, p.id, {
        action: "reject",
        reason: "wrong",
      }),
    ).toMatchObject({
      ok: true,
    });

    // A new snapshot of the same region can't replace it; a different region can be approved.
    const same = await explanation((await hotspot({ x: 0.26, y: 0.25, w: 0.25, h: 0.25 })).id, "draft");
    expect(await reviewExplanation(db, teacherId, same.id, { action: "approve" })).toMatchObject({ status: 409 });
    const elsewhere = await explanation((await hotspot({ x: 0.7, y: 0.7, w: 0.1, h: 0.1 })).id, "draft");
    expect(
      await reviewExplanation(db, teacherId, elsewhere.id, {
        action: "approve",
      }),
    ).toMatchObject({ ok: true });
    // Re-approving the withdrawn one keeps the same snapshot, so it is allowed.
    expect(await reviewExplanation(db, teacherId, p.id, { action: "approve" })).toMatchObject({ ok: true });
  });

  it("shows only the latest explanation of a region snapshotted twice", async () => {
    await db.lecture.update({
      where: { id: lectureId },
      data: { holdout: false },
    });
    const older = await published();
    const newer = await published((await hotspot({ x: 0.26, y: 0.25, w: 0.25, h: 0.25 })).id);
    expect((await listPublished(db, lectureId)).map((p) => p.id)).toEqual([newer.id]);
    expect(await act(TREATED, older.id, { action: "open" })).toMatchObject({
      status: 404,
    });
  });

  it("refuses explanations from another lecture", async () => {
    const p = await published();
    const other = await db.lecture.create({
      data: {
        teacherId,
        name: "L2",
        topic: "T",
        joinCode: `X${Math.random().toString(36).slice(2, 7).toUpperCase()}`,
        pdfUrl: `https://example.test/${crypto.randomUUID()}.pdf`,
        pageCount: 1,
      },
      select: { id: true },
    });
    expect(await studentAction(db, TREATED, other.id, p.id, { action: "open" })).toMatchObject({ status: 404 });
  });
});
