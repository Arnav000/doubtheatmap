import { after } from "next/server";
import { z } from "zod";
import { currentTeacherId } from "@/lib/auth";
import { callAiService, drainGeneration } from "@/lib/ai-service";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { CONTEXT_MODES, type LectureExplanations } from "@/lib/explanations";
import { GRID_SIZES } from "@/lib/heatmap";
import { notFound, parseJson, unauthorized } from "@/lib/http";
import { isUuid } from "@/lib/paths";

// Queuing a job downloads the slide image first (to key the cache).
const REQUEST_TIMEOUT_MS = 30_000;

export const maxDuration = 300;

// The browser names a hotspot by its key; it never sends a bbox or counts.
// The AI service recomputes the hotspot, freezes it and queues a job.
const ExplainRequest = z.object({
  slideNumber: z.number().int().min(1),
  grid: z.union(GRID_SIZES.map((g) => z.literal(g))),
  key: z
    .string()
    .regex(/^\d{1,2}\.\d{1,2}\.\d{1,2}\.\d{1,2}$/)
    .optional(),
  contextMode: z.enum(CONTEXT_MODES).optional(),
});

type Ctx = RouteContext<"/api/teacher/lectures/[id]/explanations">;

/** Checks the flag, session and ownership. Returns the ids, or the error response. */
async function authorise(ctx: Ctx): Promise<{ id: string; teacherId: string } | { error: Response }> {
  if (!env.aiExplainEnabled()) return { error: notFound("AI explanations are turned off.") };
  const teacherId = await currentTeacherId();
  if (!teacherId) return { error: unauthorized() };
  const { id } = await ctx.params;
  if (!isUuid(id)) return { error: notFound("Lecture not found.") };
  const owned = await db.lecture.findFirst({ where: { id, teacherId }, select: { id: true } });
  if (!owned) return { error: notFound("Lecture not found.") };
  return { id, teacherId };
}

/** The lecture's explanation jobs and drafts, newest first, with AI spend against the cap. */
export async function GET(_request: Request, ctx: Ctx) {
  const auth = await authorise(ctx);
  if ("error" in auth) return auth.error;
  const res = await callAiService(`/internal/lectures/${auth.id}/explanations`, auth.teacherId);
  if (res.ok) {
    // Jobs still pending may have lost their function to a timeout: restart them.
    const data = (await res.clone().json().catch(() => null)) as LectureExplanations | null;
    if (data?.items?.some((i) => i.job.status === "queued" || i.job.status === "running")) after(drainGeneration);
  }
  return res;
}

/** "Explain this" (`key` given) or "Explain all hotspots on this slide" (no `key`). */
export async function POST(request: Request, ctx: Ctx) {
  const auth = await authorise(ctx);
  if ("error" in auth) return auth.error;
  const parsed = await parseJson(request, ExplainRequest);
  if ("error" in parsed) return parsed.error;
  const res = await callAiService(`/internal/lectures/${auth.id}/explanations`, auth.teacherId, {
    method: "POST",
    body: parsed.data,
    timeoutMs: REQUEST_TIMEOUT_MS,
  });
  if (res.ok) after(drainGeneration);
  return res;
}
