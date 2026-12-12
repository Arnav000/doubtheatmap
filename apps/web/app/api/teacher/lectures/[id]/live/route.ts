import { z } from "zod";
import { currentTeacherId } from "@/lib/auth";
import { db } from "@/lib/db";
import { setLiveSlide } from "@/lib/heatmap-data";
import { notFound, parseJson, unauthorized } from "@/lib/http";
import { isUuid } from "@/lib/paths";

const Live = z.object({ slide: z.number().int().min(1).nullable() });

/** Starts live mode on a slide, moves it, or stops it (`slide: null`). */
export async function POST(request: Request, ctx: RouteContext<"/api/teacher/lectures/[id]/live">) {
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();
  const { id } = await ctx.params;
  if (!isUuid(id)) return notFound("Lecture not found.");

  const parsed = await parseJson(request, Live);
  if ("error" in parsed) return parsed.error;

  const ok = await setLiveSlide(db, teacherId, id, parsed.data.slide);
  if (!ok) return notFound("Lecture or slide not found.");
  return Response.json({ currentSlide: parsed.data.slide });
}
