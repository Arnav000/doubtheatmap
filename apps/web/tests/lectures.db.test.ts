// Database test for creating a lecture from an upload. The unique-index error
// has to come from the real driver: its shape is what the route reads. Skipped
// when TEST_DATABASE_URL isn't set.
import { PrismaPg } from "@prisma/adapter-pg";
import { afterAll, beforeEach, describe, expect, it, vi } from "vitest";
import { POST } from "@/app/api/teacher/lectures/route";
import { PrismaClient } from "@/lib/generated/prisma/client";
import { generateJoinCode } from "@/lib/join-code";

const url = process.env.TEST_DATABASE_URL;
const mocks = vi.hoisted(() => ({ teacherId: "", db: null as unknown }));

vi.mock("server-only", () => ({}));
vi.mock("@/lib/auth", () => ({ currentTeacherId: async () => mocks.teacherId }));
vi.mock("@/lib/ai-service", () => ({ callAiService: async () => Response.json({}) }));
vi.mock("@/lib/db", () => ({
  get db() {
    return mocks.db;
  },
}));
vi.mock("@/lib/join-code", () => ({ generateJoinCode: vi.fn() }));
vi.mock("@vercel/blob", () => ({
  BlobNotFoundError: class extends Error {},
  del: vi.fn(),
  head: async (pathname: string) => ({
    url: `https://store.example/${pathname}`,
    contentType: "application/pdf",
    size: 1000,
  }),
}));

describe.skipIf(!url)("creating a lecture (database)", () => {
  const db = new PrismaClient({ adapter: new PrismaPg({ connectionString: url ?? "" }) });
  mocks.db = db;
  afterAll(() => db.$disconnect());

  beforeEach(async () => {
    await db.teacher.deleteMany();
    const teacher = await db.teacher.create({ data: { email: "t@example.com", passwordHash: "x", name: "T" } });
    mocks.teacherId = teacher.id;
    vi.mocked(generateJoinCode).mockReset();
  });

  function create(file: string) {
    const body = { name: "Bayes", topic: "Probability", pathname: `uploads/${mocks.teacherId}/${file}` };
    return POST(new Request("http://localhost/api/teacher/lectures", { method: "POST", body: JSON.stringify(body) }));
  }

  it("says so when an upload was already used", async () => {
    vi.mocked(generateJoinCode).mockReturnValueOnce("AAA234").mockReturnValue("BBB234");
    expect((await create("a.pdf")).status).toBe(201);

    const again = await create("a.pdf");
    expect(again.status).toBe(409);
    expect(await again.json()).toEqual({ error: "This upload was already used." });
    expect(await db.lecture.count()).toBe(1);
  });

  it("retries a join code that is taken", async () => {
    vi.mocked(generateJoinCode).mockReturnValueOnce("AAA234").mockReturnValueOnce("AAA234").mockReturnValue("BBB234");
    expect((await create("a.pdf")).status).toBe(201);

    const second = await create("b.pdf");
    expect(second.status).toBe(201);
    expect((await second.json()).lecture.joinCode).toBe("BBB234");
  });
});
