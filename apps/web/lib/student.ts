import "server-only";
import { db } from "@/lib/db";
import { normaliseJoinCode } from "@/lib/join-code";
import { currentParticipantId } from "@/lib/participant";

/**
 * The lecture behind a join code plus this browser's participant id, or null
 * if the code is unknown or the browser never joined this lecture. The
 * participant cookie is bound to one lecture, so it can't read another.
 */
export async function studentContext(rawCode: string) {
  const lecture = await db.lecture.findUnique({
    where: { joinCode: normaliseJoinCode(rawCode) },
    select: { id: true, currentSlide: true },
  });
  if (!lecture) return null;
  const participantId = await currentParticipantId(lecture.id);
  return participantId ? { lecture, participantId } : null;
}
