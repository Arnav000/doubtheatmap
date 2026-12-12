import "server-only";
import { cookies } from "next/headers";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import {
  PARTICIPANT_TTL_SECONDS,
  participantCookieName,
  signParticipant,
  verifyParticipant,
} from "@/lib/tokens";

/** The participant id from this lecture's signed cookie, or null. */
export async function currentParticipantId(lectureId: string): Promise<string | null> {
  const token = (await cookies()).get(participantCookieName(lectureId))?.value;
  if (!token) return null;
  const claims = await verifyParticipant(token, lectureId, env.participantSecret());
  return claims?.participantId ?? null;
}

/** Reuses this browser's participant for the lecture if it has one, otherwise
 * creates one. The id comes from Postgres, never from the client. */
export async function joinLecture(lectureId: string): Promise<string> {
  const existing = await currentParticipantId(lectureId);
  if (existing) {
    const stillExists = await db.participant.findUnique({ where: { id: existing }, select: { id: true } });
    if (stillExists) return existing;
  }

  const participant = await db.participant.create({ data: { lectureId }, select: { id: true } });
  const token = await signParticipant(
    { participantId: participant.id, lectureId },
    env.participantSecret(),
  );
  (await cookies()).set(participantCookieName(lectureId), token, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge: PARTICIPANT_TTL_SECONDS,
  });
  return participant.id;
}
