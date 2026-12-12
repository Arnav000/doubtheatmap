// Browser-safe join-code rules (no node:crypto), shared with the server.

// No 0/O/1/I/L: codes are read off a projector and typed on phones.
export const JOIN_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789";
export const JOIN_CODE_LENGTH = 6;

/** Uppercases and strips anything outside the alphabet (spaces, dashes). */
export function normaliseJoinCode(raw: string): string {
  return raw
    .toUpperCase()
    .split("")
    .filter((ch) => JOIN_CODE_ALPHABET.includes(ch))
    .join("")
    .slice(0, JOIN_CODE_LENGTH);
}
