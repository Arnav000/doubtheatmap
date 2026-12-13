import { currentTeacherId } from "@/lib/auth";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { notFound, parseJson, unauthorized } from "@/lib/http";
import { isUuid } from "@/lib/paths";
import { ReviewInput, reviewExplanation } from "@/lib/review";

/** Approve, edit then approve, or reject a draft. Ownership is checked inside the write. */
export async function POST(request: Request, ctx: RouteContext<"/api/teacher/explanations/[id]/review">) {
  if (!env.aiExplainEnabled()) return notFound("AI explanations are turned off.");
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();
  const { id } = await ctx.params;
  if (!isUuid(id)) return notFound("Draft not found.");

  const parsed = await parseJson(request, ReviewInput);
  if ("error" in parsed) return parsed.error;
  const result = await reviewExplanation(db, teacherId, id, parsed.data);
  if (!result.ok) return Response.json({ error: result.error }, { status: result.status });
  return Response.json({ status: result.status });
}
