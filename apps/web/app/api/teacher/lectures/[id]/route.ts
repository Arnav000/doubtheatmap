import { currentTeacherId } from "@/lib/auth";
import { db } from "@/lib/db";
import { z } from "zod";
import { env } from "@/lib/env";
import { notFound, parseJson, unauthorized } from "@/lib/http";
import { isUuid } from "@/lib/paths";
import { setHoldout } from "@/lib/study";

/** Status for the lecture page to poll while text extraction runs. */
export async function GET(_request: Request, ctx: RouteContext<"/api/teacher/lectures/[id]">) {
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();
  const { id } = await ctx.params;
  if (!isUuid(id)) return notFound("Lecture not found.");

  // Filtering by teacherId makes another teacher's lecture look like a 404,
  // so lecture ids can't be probed.
  const lecture = await db.lecture.findFirst({
    where: { id, teacherId },
    select: { id: true, textStatus: true, textError: true },
  });
  if (!lecture) return notFound("Lecture not found.");
  return Response.json({ lecture });
}

const LectureSettings = z.object({ holdout: z.boolean() });

/** Runs the lecture as a study (holdout on) or not. Locked once students have opened an explanation. */
export async function PATCH(request: Request, ctx: RouteContext<"/api/teacher/lectures/[id]">) {
  if (!env.aiExplainEnabled()) return notFound("AI explanations are turned off.");
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();
  const { id } = await ctx.params;
  if (!isUuid(id)) return notFound("Lecture not found.");

  const parsed = await parseJson(request, LectureSettings);
  if ("error" in parsed) return parsed.error;
  const result = await setHoldout(db, teacherId, id, parsed.data.holdout);
  if (!result.ok) return Response.json({ error: result.error }, { status: result.status });
  return Response.json(result.value);
}
