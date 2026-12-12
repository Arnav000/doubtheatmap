import { SignJWT, jwtVerify } from "jose";

// Pure token helpers (no Next.js or DB imports) so the proxy, route handlers
// and unit tests can all share them.

export const SESSION_COOKIE = "dh_session";
export const SESSION_TTL_SECONDS = 8 * 60 * 60;

export const PARTICIPANT_TTL_SECONDS = 12 * 60 * 60;

/** One cookie per lecture, so joining a second lecture doesn't evict the first. */
export function participantCookieName(lectureId: string): string {
  return `dh_p_${lectureId}`;
}

function key(secret: string): Uint8Array {
  return new TextEncoder().encode(secret);
}

export interface SessionClaims {
  teacherId: string;
}

export async function signSession(claims: SessionClaims, secret: string): Promise<string> {
  return new SignJWT({ typ: "session" })
    .setProtectedHeader({ alg: "HS256" })
    .setSubject(claims.teacherId)
    .setIssuedAt()
    .setExpirationTime(`${SESSION_TTL_SECONDS}s`)
    .sign(key(secret));
}

export async function verifySession(token: string, secret: string): Promise<SessionClaims | null> {
  try {
    const { payload } = await jwtVerify(token, key(secret), { algorithms: ["HS256"] });
    if (payload.typ !== "session" || typeof payload.sub !== "string") return null;
    return { teacherId: payload.sub };
  } catch {
    return null;
  }
}

export interface ParticipantClaims {
  participantId: string;
  lectureId: string;
}

export async function signParticipant(claims: ParticipantClaims, secret: string): Promise<string> {
  return new SignJWT({ typ: "participant", lid: claims.lectureId })
    .setProtectedHeader({ alg: "HS256" })
    .setSubject(claims.participantId)
    .setIssuedAt()
    .setExpirationTime(`${PARTICIPANT_TTL_SECONDS}s`)
    .sign(key(secret));
}

/** Returns null unless the token is valid AND was issued for `lectureId`. */
export async function verifyParticipant(
  token: string,
  lectureId: string,
  secret: string,
): Promise<ParticipantClaims | null> {
  try {
    const { payload } = await jwtVerify(token, key(secret), { algorithms: ["HS256"] });
    if (payload.typ !== "participant" || typeof payload.sub !== "string") return null;
    if (payload.lid !== lectureId) return null;
    return { participantId: payload.sub, lectureId };
  } catch {
    return null;
  }
}
