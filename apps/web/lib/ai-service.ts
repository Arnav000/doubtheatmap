import "server-only";
import { env } from "@/lib/env";

const DEFAULT_TIMEOUT_MS = 10_000;

/**
 * Calls the AI service server to server and turns its answer into a Response
 * for the browser. Callers must already have checked the teacher's session and
 * lecture ownership; the service re-checks ownership using X-Teacher-Id.
 *
 * FastAPI errors look like `{"detail": ...}`; they're reshaped to this app's
 * `{"error": "..."}`. If the service is missing or down the result is a 503 or
 * 502, and the rest of the page keeps working.
 */
export async function callAiService(
  path: string,
  teacherId: string,
  init: { method?: "GET" | "POST"; body?: unknown; timeoutMs?: number } = {},
): Promise<Response> {
  const service = env.aiService();
  if (!service) {
    return Response.json({ error: "The AI service isn't configured." }, { status: 503 });
  }

  let res: Response;
  try {
    res = await fetch(`${service.url}${path}`, {
      method: init.method ?? "GET",
      headers: {
        "X-Internal-Secret": service.secret,
        "X-Teacher-Id": teacherId,
        ...(init.body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      cache: "no-store",
      signal: AbortSignal.timeout(init.timeoutMs ?? DEFAULT_TIMEOUT_MS),
    });
  } catch {
    return Response.json({ error: "The AI service isn't responding. Try again shortly." }, { status: 502 });
  }

  const payload: unknown = await res.json().catch(() => null);
  if (res.ok) {
    return Response.json(payload, { status: res.status, headers: { "Cache-Control": "private, no-store" } });
  }
  if (res.status === 401) {
    // Our own secret was refused: a deployment misconfiguration, not the teacher's fault.
    console.error("AI service rejected INTERNAL_SECRET");
    return Response.json({ error: "The AI service isn't configured correctly." }, { status: 502 });
  }
  const detail = (payload as { detail?: unknown } | null)?.detail;
  const message = typeof detail === "string" ? detail : "Invalid request.";
  return Response.json({ error: message }, { status: res.status >= 500 ? 502 : res.status });
}
