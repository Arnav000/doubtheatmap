import { currentTeacherId } from "@/lib/auth";
import { callAiService } from "@/lib/ai-service";
import { db } from "@/lib/db";
import { parseGridSize } from "@/lib/heatmap";
import { notFound, unauthorized } from "@/lib/http";
import { isUuid } from "@/lib/paths";

/** Live hotspots for every slide of the lecture (`?grid=12`), computed by the AI service. */
export async function GET(request: Request, ctx: RouteContext<"/api/teacher/lectures/[id]/hotspots">) {
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();
  const { id } = await ctx.params;
  if (!isUuid(id)) return notFound("Lecture not found.");
  const owned = await db.lecture.findFirst({ where: { id, teacherId }, select: { id: true } });
  if (!owned) return notFound("Lecture not found.");

  const grid = parseGridSize(new URL(request.url).searchParams.get("grid"));
  return callAiService(`/internal/lectures/${id}/hotspots?grid=${grid}`, teacherId);
}
