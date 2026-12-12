import "server-only";
import { db } from "@/lib/db";
import { windowStart } from "@/lib/rate-limit-window";

export interface Limit {
  /** Bucket key, e.g. `login:ip:1.2.3.4`. */
  key: string;
  max: number;
  windowSeconds: number;
}


/**
 * Fixed-window counter in Postgres: one atomic upsert per check, no extra
 * service. Returns true if the request is allowed. All limits are counted
 * even when an earlier one already fails, so hammering one key can't be used
 * to dodge another.
 */
export async function allow(limits: Limit[], now = new Date()): Promise<boolean> {
  let allowed = true;
  for (const limit of limits) {
    const start = windowStart(now, limit.windowSeconds);
    const rows = await db.$queryRaw<{ count: number }[]>`
      INSERT INTO "RateLimitBucket" ("key", "windowStart", "count")
      VALUES (${limit.key}, ${start}, 1)
      ON CONFLICT ("key", "windowStart")
      DO UPDATE SET "count" = "RateLimitBucket"."count" + 1
      RETURNING "count"`;
    if (rows[0].count > limit.max) allowed = false;
  }
  // Opportunistic cleanup of old windows (~1% of calls).
  if (Math.random() < 0.01) {
    await db.$executeRaw`DELETE FROM "RateLimitBucket" WHERE "windowStart" < ${new Date(now.getTime() - 24 * 3600 * 1000)}`;
  }
  return allowed;
}

/** Client IP as seen by Vercel's edge (first X-Forwarded-For hop). */
export function clientIp(headers: Headers): string {
  return headers.get("x-forwarded-for")?.split(",")[0]?.trim() || "unknown";
}

export function tooManyRequests(): Response {
  return Response.json({ error: "Too many requests. Try again in a few minutes." }, { status: 429 });
}
