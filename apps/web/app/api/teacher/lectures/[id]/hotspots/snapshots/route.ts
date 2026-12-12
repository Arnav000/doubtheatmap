import { z } from "zod";
import { currentTeacherId } from "@/lib/auth";
import { callAiService } from "@/lib/ai-service";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { GRID_SIZES } from "@/lib/heatmap";
import { notFound, parseJson, unauthorized } from "@/lib/http";
import { isUuid } from "@/lib/paths";

// The browser names a hotspot by its key; it never sends a bbox or counts.
// The AI service recomputes the hotspot and freezes what it finds.
const SnapshotRequest = z.object({
  slideNumber: z.number().int().min(1),
  grid: z.union(GRID_SIZES.map((g) => z.literal(g))),
  key: z
    .string()
    .regex(/^\d{1,2}\.\d{1,2}\.\d{1,2}\.\d{1,2}$/)
    .optional(),
});

/** "Explain this" (`key` given) or "Explain all hotspots on this slide" (no `key`). */
export async function POST(request: Request, ctx: RouteContext<"/api/teacher/lectures/[id]/hotspots/snapshots">) {
  if (!env.aiExplainEnabled()) return notFound("AI explanations are turned off.");
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();
  const { id } = await ctx.params;
  if (!isUuid(id)) return notFound("Lecture not found.");

  const parsed = await parseJson(request, SnapshotRequest);
  if ("error" in parsed) return parsed.error;
  const owned = await db.lecture.findFirst({ where: { id, teacherId }, select: { id: true } });
  if (!owned) return notFound("Lecture not found.");

  return callAiService(`/internal/lectures/${id}/hotspots/snapshots`, teacherId, {
    method: "POST",
    body: parsed.data,
  });
}
