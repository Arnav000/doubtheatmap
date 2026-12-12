import { db } from "@/lib/db";
import { notFound, unauthorized } from "@/lib/http";
import { removeMark } from "@/lib/marks";
import { markLimits } from "@/lib/mark-limits";
import { isUuid } from "@/lib/paths";
import { allow, tooManyRequests } from "@/lib/rate-limit";
import { studentContext } from "@/lib/student";

export async function DELETE(_request: Request, ctx: RouteContext<"/api/l/[code]/marks/[markId]">) {
  const { code, markId } = await ctx.params;
  const student = await studentContext(code);
  if (!student) return unauthorized();
  if (!isUuid(markId)) return notFound("Mark not found.");

  if (!(await allow(markLimits(student.participantId, student.lecture.id)))) return tooManyRequests();

  // Only the student's own mark matches; anyone else's looks missing.
  const removed = await removeMark(db, student.participantId, markId);
  return removed ? new Response(null, { status: 204 }) : notFound("Mark not found.");
}
