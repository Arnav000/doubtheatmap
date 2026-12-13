import { currentTeacherId } from "@/lib/auth";
import { callAiService } from "@/lib/ai-service";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { notFound, unauthorized } from "@/lib/http";
import { isUuid } from "@/lib/paths";

/**
 * The lecture's pilot dashboard as JSON, or with `?format=csv` the anonymous
 * export (one row per student per explanation opened; students numbered S001...).
 */
export async function GET(request: Request, ctx: RouteContext<"/api/teacher/lectures/[id]/dashboard">) {
  if (!env.aiExplainEnabled()) return notFound("AI explanations are turned off.");
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();
  const { id } = await ctx.params;
  if (!isUuid(id)) return notFound("Lecture not found.");
  const owned = await db.lecture.findFirst({ where: { id, teacherId }, select: { id: true } });
  if (!owned) return notFound("Lecture not found.");
  const csv = new URL(request.url).searchParams.get("format") === "csv";
  return callAiService(`/internal/lectures/${id}/${csv ? "export.csv" : "dashboard"}`, teacherId);
}
