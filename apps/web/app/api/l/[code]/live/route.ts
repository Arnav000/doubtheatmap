import { db } from "@/lib/db";
import { touchParticipant } from "@/lib/heatmap-data";
import { unauthorized } from "@/lib/http";
import { liveEtag } from "@/lib/live";
import { studentContext } from "@/lib/student";

/**
 * Which slide the teacher is presenting. Students poll this every 2 s
 * (D-014). It answers 304 when nothing changed, and it is not rate limited:
 * a limiter would add a database write to every poll.
 */
export async function GET(request: Request, ctx: RouteContext<"/api/l/[code]/live">) {
  const student = await studentContext((await ctx.params).code);
  if (!student) return unauthorized();
  await touchParticipant(db, student.participantId);

  const { currentSlide } = student.lecture;
  const etag = liveEtag(currentSlide);
  const headers = { ETag: etag, "Cache-Control": "private, no-cache" };
  if (request.headers.get("if-none-match") === etag) return new Response(null, { status: 304, headers });
  return Response.json({ currentSlide }, { headers });
}
