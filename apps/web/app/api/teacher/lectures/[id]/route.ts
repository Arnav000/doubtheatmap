import { currentTeacherId } from "@/lib/auth";
import { db } from "@/lib/db";
import { notFound, unauthorized } from "@/lib/http";
import { isUuid } from "@/lib/paths";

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
