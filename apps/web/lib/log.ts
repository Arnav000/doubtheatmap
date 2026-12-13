/**
 * Structured logs: one JSON object per line, the same shape as the AI
 * service's (services/ai/app/logs.py), so one search over request_id finds
 * both sides of a call. Never put student data in fields: ids only.
 */
export function log(level: "info" | "warn" | "error", msg: string, fields: Record<string, unknown> = {}): void {
  const line = JSON.stringify({ ts: new Date().toISOString(), level, msg, ...fields });
  if (level === "error") console.error(line);
  else if (level === "warn") console.warn(line);
  else console.log(line);
}
