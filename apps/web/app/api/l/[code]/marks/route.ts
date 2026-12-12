import { db } from "@/lib/db";
import { parseJson, unauthorized } from "@/lib/http";
import { MARK_ERRORS, MarkInput, addMark } from "@/lib/marks";
import { allow, tooManyRequests } from "@/lib/rate-limit";
import { studentContext } from "@/lib/student";
import { markLimits } from "@/lib/mark-limits";

export async function POST(request: Request, ctx: RouteContext<"/api/l/[code]/marks">) {
  const student = await studentContext((await ctx.params).code);
  if (!student) return unauthorized();

  const parsed = await parseJson(request, MarkInput);
  if ("error" in parsed) return parsed.error;

  if (!(await allow(markLimits(student.participantId, student.lecture.id)))) return tooManyRequests();

  const result = await addMark(db, student.participantId, student.lecture.id, parsed.data);
  if ("error" in result) {
    const { status, message } = MARK_ERRORS[result.error];
    return Response.json({ error: message }, { status });
  }
  return Response.json({ mark: result.mark }, { status: 201 });
}
