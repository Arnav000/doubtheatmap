/**
 * Where to go after logging in. Only same-site absolute paths are allowed:
 * `//evil.com` and `/\evil.com` are rejected because browsers treat both as
 * links to another host, which would turn `?next=` into an open redirect.
 */
export function safeNextPath(next: string | null | undefined, fallback = "/teacher"): string {
  if (!next || !/^\/(?![/\\])/.test(next)) return fallback;
  if (/[\u0000-\u001f]/.test(next)) return fallback;
  return next;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** IDs are Postgres UUIDs; anything else can't match a row (and would make
 * Prisma throw a 500 instead of the 404 it should be). */
export function isUuid(value: string): boolean {
  return UUID.test(value);
}
