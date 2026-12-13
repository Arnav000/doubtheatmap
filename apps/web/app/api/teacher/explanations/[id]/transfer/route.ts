import { currentTeacherId } from "@/lib/auth";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { notFound, parseJson, unauthorized } from "@/lib/http";
import { isUuid } from "@/lib/paths";
import { TransferInput, setTransferQuestion } from "@/lib/study";

/** Writes the teacher's transfer question for an approved explanation. Ownership is checked inside the write. */
export async function PUT(request: Request, ctx: RouteContext<"/api/teacher/explanations/[id]/transfer">) {
  if (!env.aiExplainEnabled()) return notFound("AI explanations are turned off.");
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();
  const { id } = await ctx.params;
  if (!isUuid(id)) return notFound("Explanation not found.");

  const parsed = await parseJson(request, TransferInput);
  if ("error" in parsed) return parsed.error;
  const result = await setTransferQuestion(db, teacherId, id, parsed.data);
  if (!result.ok) return Response.json({ error: result.error }, { status: result.status });
  return Response.json(result.value);
}
