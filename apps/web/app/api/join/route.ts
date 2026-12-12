import { z } from "zod";
import { db } from "@/lib/db";
import { parseJson } from "@/lib/http";
import { normaliseJoinCode } from "@/lib/join-code";
import { joinLecture } from "@/lib/participant";
import { allow, clientIp, tooManyRequests } from "@/lib/rate-limit";

const Join = z.object({ code: z.string().max(40) });

export async function POST(request: Request) {
  const parsed = await parseJson(request, Join);
  if ("error" in parsed) return parsed.error;
  const code = normaliseJoinCode(parsed.data.code);

  // A whole class can sit behind one campus NAT address, so the per-IP limit
  // is generous; it only stops brute-forcing join codes.
  const ok = await allow([{ key: `join:ip:${clientIp(request.headers)}`, max: 600, windowSeconds: 600 }]);
  if (!ok) return tooManyRequests();

  const lecture = await db.lecture.findUnique({ where: { joinCode: code }, select: { id: true } });
  if (!lecture) {
    return Response.json({ error: "No lecture uses that code. Check it with your teacher." }, { status: 404 });
  }

  const perLectureOk = await allow([{ key: `join:lecture:${lecture.id}`, max: 2000, windowSeconds: 600 }]);
  if (!perLectureOk) return tooManyRequests();

  await joinLecture(lecture.id);
  return Response.json({ code });
}
