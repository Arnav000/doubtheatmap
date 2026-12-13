import { after } from "next/server";
import { currentTeacherId } from "@/lib/auth";
import { callAiService, drainGeneration } from "@/lib/ai-service";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { notFound, unauthorized } from "@/lib/http";
import { isUuid } from "@/lib/paths";

export const maxDuration = 300;

/**
 * Asks for a new draft of the same frozen hotspot, from a finished job (done
 * or failed). The AI service checks ownership again, the cost cap, and logs
 * the review action in the same transaction as the new job.
 */
export async function POST(_request: Request, ctx: RouteContext<"/api/teacher/jobs/[id]/regenerate">) {
  if (!env.aiExplainEnabled()) return notFound("AI explanations are turned off.");
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();
  const { id } = await ctx.params;
  if (!isUuid(id)) return notFound("Job not found.");
  const owned = await db.generationJob.findFirst({
    where: { id, hotspot: { slide: { lecture: { teacherId } } } },
    select: { id: true },
  });
  if (!owned) return notFound("Job not found.");

  const res = await callAiService(`/internal/jobs/${id}/regenerate`, teacherId, { method: "POST", timeoutMs: 30_000 });
  if (res.ok) after(drainGeneration);
  return res;
}
