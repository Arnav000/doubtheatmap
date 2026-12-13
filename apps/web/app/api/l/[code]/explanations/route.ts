import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { notFound, unauthorized } from "@/lib/http";
import { studentContext } from "@/lib/student";
import { listPublished } from "@/lib/study";
import type { PublishedRegion } from "@/lib/study-types";

/** Where this lecture's published explanations are: ids and boxes only, never their content. */
export async function GET(_request: Request, ctx: RouteContext<"/api/l/[code]/explanations">) {
  if (!env.aiExplainEnabled()) return notFound("AI explanations are turned off.");
  const student = await studentContext((await ctx.params).code);
  if (!student) return unauthorized();
  const regions: PublishedRegion[] = (await listPublished(db, student.lecture.id)).map(({ id, slideNumber, bbox }) => ({
    id,
    slideNumber,
    bbox,
  }));
  return Response.json({ regions });
}
