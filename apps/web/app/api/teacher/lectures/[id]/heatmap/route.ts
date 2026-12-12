import { currentTeacherId } from "@/lib/auth";
import { db } from "@/lib/db";
import { parseGridSize } from "@/lib/heatmap";
import { lectureHeatmap } from "@/lib/heatmap-data";
import { notFound, unauthorized } from "@/lib/http";
import { isUuid } from "@/lib/paths";

/** Per-slide counts plus the grid for one slide (`?slide=3&grid=12`). */
export async function GET(request: Request, ctx: RouteContext<"/api/teacher/lectures/[id]/heatmap">) {
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();
  const { id } = await ctx.params;
  if (!isUuid(id)) return notFound("Lecture not found.");

  const params = new URL(request.url).searchParams;
  const slide = Number(params.get("slide") ?? "1");
  const heatmap = await lectureHeatmap(
    db,
    teacherId,
    id,
    Number.isInteger(slide) && slide > 0 ? slide : 1,
    parseGridSize(params.get("grid")),
  );
  if (!heatmap) return notFound("Lecture not found.");
  return Response.json(heatmap, { headers: { "Cache-Control": "private, no-store" } });
}
