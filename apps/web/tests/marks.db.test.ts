// Database tests for the mark rules: the cap, ownership and lecture isolation.
// They need a database migrated by `prisma migrate deploy` (CI provides one)
// and are skipped when TEST_DATABASE_URL isn't set.
import { PrismaPg } from "@prisma/adapter-pg";
import { afterAll, beforeEach, describe, expect, it, vi } from "vitest";
import { PrismaClient } from "@/lib/generated/prisma/client";
import { lectureHeatmap, setLiveSlide, touchFromPoll, touchParticipant } from "@/lib/heatmap-data";
import { MAX_REGION_MARKS, addMark, listMarks, removeMark } from "@/lib/marks";

const url = process.env.TEST_DATABASE_URL;
// PGlite (`prisma dev`) serialises connections, so the race test only runs
// against a real Postgres (CI sets TEST_DB_CONCURRENT=1).
const concurrent = process.env.TEST_DB_CONCURRENT === "1";

describe.skipIf(!url)("confusion marks (database)", () => {
  const db = new PrismaClient({ adapter: new PrismaPg({ connectionString: url ?? "" }) });
  afterAll(() => db.$disconnect());

  interface Fixture {
    teacherId: string;
    otherTeacherId: string;
    lectureId: string;
    slideIds: string[];
    otherLectureId: string;
    otherSlideId: string;
    alice: string;
    bob: string;
    outsider: string;
  }
  let f: Fixture;

  async function lecture(teacherId: string, tag: string, pages: number) {
    return db.lecture.create({
      data: {
        teacherId,
        name: `Lecture ${tag}`,
        topic: "Test",
        joinCode: `T${tag}${Math.random().toString(36).slice(2, 7).toUpperCase()}`,
        pdfUrl: `https://example.test/${tag}-${crypto.randomUUID()}.pdf`,
        pageCount: pages,
        slides: {
          create: Array.from({ length: pages }, (_, i) => ({ slideNumber: i + 1, imageUrl: `https://x/${i + 1}.jpg` })),
        },
      },
      select: { id: true, slides: { orderBy: { slideNumber: "asc" }, select: { id: true } } },
    });
  }

  beforeEach(async () => {
    await db.$executeRawUnsafe('TRUNCATE "Teacher", "RateLimitBucket" CASCADE');
    const [teacher, other] = await Promise.all([
      db.teacher.create({ data: { name: "T", email: "t@example.test", passwordHash: "x" }, select: { id: true } }),
      db.teacher.create({ data: { name: "O", email: "o@example.test", passwordHash: "x" }, select: { id: true } }),
    ]);
    const a = await lecture(teacher.id, "A", 3);
    const b = await lecture(other.id, "B", 1);
    const [alice, bob, outsider] = await Promise.all([
      db.participant.create({ data: { lectureId: a.id }, select: { id: true } }),
      db.participant.create({ data: { lectureId: a.id }, select: { id: true } }),
      db.participant.create({ data: { lectureId: b.id }, select: { id: true } }),
    ]);
    f = {
      teacherId: teacher.id,
      otherTeacherId: other.id,
      lectureId: a.id,
      slideIds: a.slides.map((s) => s.id),
      otherLectureId: b.id,
      otherSlideId: b.slides[0].id,
      alice: alice.id,
      bob: bob.id,
      outsider: outsider.id,
    };
  });

  const point = (slideId: string, x = 0.5, y = 0.5) => ({ slideId, x, y });

  it("stores a region mark and restores it for its owner only", async () => {
    const result = await addMark(db, f.alice, f.lectureId, point(f.slideIds[0], 0.25, 0.75));
    expect(result).toMatchObject({ mark: { x: 0.25, y: 0.75, wholeSlide: false } });
    expect(await listMarks(db, f.alice)).toHaveLength(1);
    expect(await listMarks(db, f.bob)).toHaveLength(0);
  });

  it(`caps region marks at ${MAX_REGION_MARKS} per student per slide`, async () => {
    for (let i = 0; i < MAX_REGION_MARKS; i++) {
      expect(await addMark(db, f.alice, f.lectureId, point(f.slideIds[0]))).toHaveProperty("mark");
    }
    expect(await addMark(db, f.alice, f.lectureId, point(f.slideIds[0]))).toEqual({ error: "limit_reached" });
    // The cap is per student and per slide.
    expect(await addMark(db, f.bob, f.lectureId, point(f.slideIds[0]))).toHaveProperty("mark");
    expect(await addMark(db, f.alice, f.lectureId, point(f.slideIds[1]))).toHaveProperty("mark");
  });

  it("allows one whole-slide mark per slide, outside the region cap", async () => {
    for (let i = 0; i < MAX_REGION_MARKS; i++) await addMark(db, f.alice, f.lectureId, point(f.slideIds[0]));
    const whole = await addMark(db, f.alice, f.lectureId, { slideId: f.slideIds[0], wholeSlide: true });
    expect(whole).toMatchObject({ mark: { wholeSlide: true, x: null, y: null } });
    expect(await addMark(db, f.alice, f.lectureId, { slideId: f.slideIds[0], wholeSlide: true })).toEqual({
      error: "already_marked",
    });
  });

  it("frees a slot when a mark is removed", async () => {
    const marks = [];
    for (let i = 0; i < MAX_REGION_MARKS; i++) marks.push(await addMark(db, f.alice, f.lectureId, point(f.slideIds[0])));
    const first = marks[0];
    if (!("mark" in first)) throw new Error("expected a mark");
    expect(await removeMark(db, f.alice, first.mark.id)).toBe(true);
    expect(await addMark(db, f.alice, f.lectureId, point(f.slideIds[0]))).toHaveProperty("mark");
  });

  it("won't let a student remove someone else's mark", async () => {
    const result = await addMark(db, f.alice, f.lectureId, point(f.slideIds[0]));
    if (!("mark" in result)) throw new Error("expected a mark");
    expect(await removeMark(db, f.bob, result.mark.id)).toBe(false);
    expect(await removeMark(db, f.outsider, result.mark.id)).toBe(false);
    expect(await listMarks(db, f.alice)).toHaveLength(1);
  });

  it("won't let a participant mark another lecture's slides", async () => {
    // A slide from another lecture is not found in this one.
    expect(await addMark(db, f.alice, f.lectureId, point(f.otherSlideId))).toEqual({ error: "slide_not_found" });
    // A participant can't act in a lecture they didn't join, even with a valid slide.
    expect(await addMark(db, f.outsider, f.lectureId, point(f.slideIds[0]))).toEqual({ error: "slide_not_found" });
    expect(await addMark(db, f.alice, f.otherLectureId, point(f.otherSlideId))).toEqual({ error: "slide_not_found" });
    expect(await db.confusionMark.count()).toBe(0);
  });

  it("enforces the point shape in the database too", async () => {
    await expect(
      db.$executeRaw`INSERT INTO "ConfusionMark" ("slideId", "participantId", "x", "y")
                     VALUES (${f.slideIds[0]}::uuid, ${f.alice}::uuid, 1.5, 0.5)`,
    ).rejects.toThrow();
    await expect(
      db.$executeRaw`INSERT INTO "ConfusionMark" ("slideId", "participantId", "wholeSlide", "x", "y")
                     VALUES (${f.slideIds[0]}::uuid, ${f.alice}::uuid, true, 0.5, 0.5)`,
    ).rejects.toThrow();
    // A region mark must have both coordinates.
    await expect(
      db.$executeRaw`INSERT INTO "ConfusionMark" ("slideId", "participantId")
                     VALUES (${f.slideIds[0]}::uuid, ${f.alice}::uuid)`,
    ).rejects.toThrow();
    await expect(
      db.$executeRaw`INSERT INTO "ConfusionMark" ("slideId", "participantId", "x")
                     VALUES (${f.slideIds[0]}::uuid, ${f.alice}::uuid, 0.5)`,
    ).rejects.toThrow();
    expect(await db.confusionMark.count()).toBe(0);
  });

  it("builds the teacher's heatmap from unique students", async () => {
    await addMark(db, f.alice, f.lectureId, point(f.slideIds[0], 0.1, 0.1));
    await addMark(db, f.alice, f.lectureId, point(f.slideIds[0], 0.11, 0.12));
    await addMark(db, f.bob, f.lectureId, point(f.slideIds[0], 0.12, 0.1));
    await addMark(db, f.bob, f.lectureId, { slideId: f.slideIds[0], wholeSlide: true });
    await addMark(db, f.bob, f.lectureId, point(f.slideIds[2], 0.9, 0.9));

    const heatmap = await lectureHeatmap(db, f.teacherId, f.lectureId, 1, 8);
    expect(heatmap?.joined).toBe(2);
    expect(heatmap?.slides).toEqual([
      { slideNumber: 1, students: 2, marks: 4, wholeSlide: 1 },
      { slideNumber: 2, students: 0, marks: 0, wholeSlide: 0 },
      { slideNumber: 3, students: 1, marks: 1, wholeSlide: 0 },
    ]);
    expect(heatmap?.slide?.grid.cells[0]).toBe(2);
    expect(heatmap?.slide?.grid.max).toBe(2);
    expect(heatmap?.slide?.wholeSlide).toBe(1);
  });

  it("hides a lecture's heatmap and live controls from other teachers", async () => {
    expect(await lectureHeatmap(db, f.otherTeacherId, f.lectureId, 1, 8)).toBeNull();
    expect(await setLiveSlide(db, f.otherTeacherId, f.lectureId, 1)).toBe(false);
  });

  it("only goes live on a slide that exists", async () => {
    expect(await setLiveSlide(db, f.teacherId, f.lectureId, 4)).toBe(false);
    expect(await setLiveSlide(db, f.teacherId, f.lectureId, 3)).toBe(true);
    expect((await lectureHeatmap(db, f.teacherId, f.lectureId, 1, 8))?.currentSlide).toBe(3);
    expect(await setLiveSlide(db, f.teacherId, f.lectureId, null)).toBe(true);
    expect((await lectureHeatmap(db, f.teacherId, f.lectureId, 1, 8))?.currentSlide).toBeNull();
  });

  it("counts a student as active after a poll, writing at most once a minute", async () => {
    const old = new Date(Date.now() - 10 * 60 * 1000);
    await db.participant.updateMany({ where: { lectureId: f.lectureId }, data: { lastSeenAt: old } });
    expect((await lectureHeatmap(db, f.teacherId, f.lectureId, 1, 8))?.active).toBe(0);

    await touchParticipant(db, f.alice);
    const seen = (await db.participant.findUniqueOrThrow({ where: { id: f.alice } })).lastSeenAt;
    await touchParticipant(db, f.alice);
    expect((await db.participant.findUniqueOrThrow({ where: { id: f.alice } })).lastSeenAt).toEqual(seen);
    expect((await lectureHeatmap(db, f.teacherId, f.lectureId, 1, 8))?.active).toBe(1);
  });

  it("the live poll writes again a minute after its own last write, and not before", async () => {
    const old = new Date(Date.now() - 10 * 60_000);
    const age = (id: string) => db.participant.update({ where: { id }, data: { lastSeenAt: old } });
    const poll = async (id: string) => {
      await touchFromPoll(db, id);
      return (await db.participant.findUniqueOrThrow({ where: { id } })).lastSeenAt > old;
    };
    vi.useFakeTimers({ toFake: ["Date"], now: Date.now() });
    try {
      await age(f.alice);
      expect(await poll(f.alice)).toBe(true);
      await age(f.alice);
      vi.advanceTimersByTime(59_000);
      expect(await poll(f.alice)).toBe(false);
      vi.advanceTimersByTime(1_000);
      expect(await poll(f.alice)).toBe(true);

      // Bob was seen moments ago (joining, or another instance): that poll writes nothing, so the next must still try.
      await touchFromPoll(db, f.bob);
      await age(f.bob);
      expect(await poll(f.bob)).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it.skipIf(!concurrent)("keeps the cap under simultaneous taps", async () => {
    const results = await Promise.all(
      Array.from({ length: 8 }, () => addMark(db, f.alice, f.lectureId, point(f.slideIds[0]))),
    );
    expect(results.filter((r) => "mark" in r)).toHaveLength(MAX_REGION_MARKS);
    expect(await db.confusionMark.count({ where: { participantId: f.alice } })).toBe(MAX_REGION_MARKS);
  });
});
