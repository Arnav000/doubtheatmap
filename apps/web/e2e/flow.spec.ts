import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

// The spec's flow: teacher uploads → students join and mark → hotspot appears
// → explain → approve → a student sees the explanation. Only the model and
// Vercel Blob are faked; the database, both services, the PDF rendering and
// the queue are real.

const DECK = readFileSync(join(__dirname, "deck.pdf"));

async function tapSlide(page: Page) {
  const slide = page.getByRole("img", { name: "Slide 1" });
  const box = (await slide.boundingBox())!;
  await slide.click({ position: { x: box.width * 0.3, y: box.height * 0.4 } });
  await expect(page.getByRole("button", { name: "Remove this mark" })).toBeVisible();
}

test("a teacher's approved explanation reaches a confused student", async ({ browser }) => {
  // Teacher signs up and uploads a 2-page deck.
  const teacher = await browser.newContext();
  const t = await teacher.newPage();
  await t.goto("/signup");
  await t.getByLabel("Name").fill("E2E Teacher");
  await t.getByLabel("Email").fill(`e2e-${Date.now()}@example.test`);
  await t.getByLabel("Password").fill(`e2e-${crypto.randomUUID()}`);
  await t.getByRole("button", { name: "Create account" }).click();
  await expect(t).toHaveURL(/\/teacher$/);

  await t.goto("/teacher/upload");
  await t.getByLabel("Lecture name").fill("Conditional probability");
  await t.getByLabel("Topic").fill("Probability");
  await t.getByLabel("Slides (PDF)").setInputFiles({
    name: "deck.pdf",
    mimeType: "application/pdf",
    buffer: DECK,
  });
  await t.getByRole("button", { name: "Upload" }).click();
  await expect(t).toHaveURL(/\/teacher\/lectures\/[0-9a-f-]{36}$/);
  const code = (await t.locator("p.font-mono").first().textContent())!.trim();
  expect(code).toMatch(/^[A-Z0-9]{6}$/);

  // Three students join and mark the same spot: the minimum for a hotspot.
  const students: Page[] = [];
  for (let i = 0; i < 3; i++) {
    const context = await browser.newContext();
    const s = await context.newPage();
    // The next slide is fetched while the student is still on this one.
    const nextSlide = s.waitForResponse((r) => r.url().endsWith("/2.jpg") && r.ok());
    await s.goto(`/join?code=${code}`);
    await s.getByRole("button", { name: "Join" }).click();
    await expect(s).toHaveURL(new RegExp(`/l/${code}$`));
    await tapSlide(s);
    await nextSlide;
    students.push(s);
  }

  // The hotspot appears on the teacher's heatmap; the teacher asks for an explanation.
  await t.getByRole("button", { name: "Explain this" }).click({ timeout: 30_000 });
  // The worker drafts it (fake model); the teacher approves it.
  await t.getByRole("button", { name: "Approve", exact: true }).click({ timeout: 30_000 });
  await expect(t.getByText("shown to students · opened by 0")).toBeVisible();

  // A student who marked the spot now sees a "?" there, and the explanation behind it.
  const s = students[0];
  await s.reload();
  await s.getByRole("button", { name: "Help with this part of the slide" }).click();
  await expect(s.getByText("among the cases where B happened")).toBeVisible();

  // The teacher's dashboard counts the hotspot and the student's open.
  await t.goto(t.url() + "/dashboard");
  const stat = (label: string) => t.getByText(label, { exact: true }).locator("xpath=following-sibling::p[1]");
  await expect(stat("Hotspots")).toHaveText("1");
  await expect(t.getByText("on 1 slide, 1 explained")).toBeVisible();
  await expect(stat("Explanations opened")).toHaveText("1");
});
