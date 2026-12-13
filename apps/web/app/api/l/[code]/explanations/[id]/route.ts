import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { notFound, parseJson, unauthorized } from "@/lib/http";
import { studyLimits } from "@/lib/mark-limits";
import { isUuid } from "@/lib/paths";
import { allow, tooManyRequests } from "@/lib/rate-limit";
import { studentContext } from "@/lib/student";
import { StudentAction, studentAction } from "@/lib/study";

/** One student's actions on a published explanation: open, answer, vote, still confused. */
export async function POST(request: Request, ctx: RouteContext<"/api/l/[code]/explanations/[id]">) {
  if (!env.aiExplainEnabled()) return notFound("AI explanations are turned off.");
  const { code, id } = await ctx.params;
  const student = await studentContext(code);
  if (!student) return unauthorized();
  if (!isUuid(id)) return notFound("Explanation not found.");

  const parsed = await parseJson(request, StudentAction);
  if ("error" in parsed) return parsed.error;
  if (!(await allow(studyLimits(student.participantId, student.lecture.id)))) return tooManyRequests();

  const result = await studentAction(db, student.participantId, student.lecture.id, id, parsed.data);
  if (!result.ok) return Response.json({ error: result.error }, { status: result.status });
  return Response.json({ panel: result.value });
}
