import "server-only";
import { env } from "@/lib/env";
import { log } from "@/lib/log";

const DEFAULT_TIMEOUT_MS = 10_000;

/**
 * Calls the AI service server to server and turns its answer into a Response
 * for the browser. Callers must already have checked the teacher's session and
 * lecture ownership; the service re-checks ownership using X-Teacher-Id.
 *
 * FastAPI errors look like `{"detail": ...}`; they're reshaped to this app's
 * `{"error": "..."}`. If the service is missing or down the result is a 503 or
 * 502, and the rest of the page keeps working.
 *
 * Each call gets a request id, sent as X-Request-Id: the service logs under it
 * (and the job ids it queued), and so does this side, so one id traces a call.
 */
export async function callAiService(
  path: string,
  teacherId: string | null,
  init: { method?: "GET" | "POST"; body?: unknown; timeoutMs?: number } = {},
): Promise<Response> {
  const service = env.aiService();
  if (!service) {
    return Response.json({ error: "The AI service isn't configured." }, { status: 503 });
  }

  const requestId = crypto.randomUUID();
  const method = init.method ?? "GET";
  const route = path.split("?")[0];
  const start = Date.now();
  let res: Response;
  try {
    res = await fetch(`${service.url}${path}`, {
      method,
      headers: {
        "X-Internal-Secret": service.secret,
        ...(teacherId === null ? {} : { "X-Teacher-Id": teacherId }),
        "X-Request-Id": requestId,
        ...(init.body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      cache: "no-store",
      signal: AbortSignal.timeout(init.timeoutMs ?? DEFAULT_TIMEOUT_MS),
    });
  } catch (e) {
    log("error", "ai service unreachable", {
      request_id: requestId,
      method,
      path: route,
      ms: Date.now() - start,
      error: e instanceof Error ? e.name : "unknown",
    });
    return Response.json({ error: "The AI service isn't responding. Try again shortly." }, { status: 502 });
  }
  log(res.status >= 500 ? "error" : "info", "ai service call", {
    request_id: requestId,
    method,
    path: route,
    status: res.status,
    ms: Date.now() - start,
  });

  if (res.ok && res.headers.get("content-type")?.startsWith("text/csv")) {
    // A download (the pilot export): passed through as it is, never cached.
    return new Response(await res.text(), {
      headers: {
        "Content-Type": res.headers.get("content-type") ?? "text/csv",
        "Content-Disposition": res.headers.get("content-disposition") ?? "attachment",
        "Cache-Control": "private, no-store",
      },
    });
  }
  const payload: unknown = await res.json().catch(() => null);
  if (res.ok) {
    return Response.json(payload, { status: res.status, headers: { "Cache-Control": "private, no-store" } });
  }
  if (res.status === 401) {
    // Our own secret was refused: a deployment misconfiguration, not the teacher's fault.
    log("error", "AI service rejected INTERNAL_SECRET", { request_id: requestId });
    return Response.json({ error: "The AI service isn't configured correctly." }, { status: 502 });
  }
  const detail = (payload as { detail?: unknown } | null)?.detail;
  const message = typeof detail === "string" ? detail : "Invalid request.";
  return Response.json({ error: message }, { status: res.status >= 500 ? 502 : res.status });
}

/**
 * Runs queued explanation jobs (the AI service claims them for 10 s, and the
 * last one may run up to about 3 minutes more). Call it inside
 * `after()`: jobs are claimed with SKIP LOCKED, so concurrent drains are safe.
 * Failures are logged, never thrown.
 */
export async function drainGeneration(): Promise<void> {
  const res = await callAiService("/internal/generation/drain", null, {
    method: "POST",
    body: {},
    timeoutMs: 290_000,
  });
  if (!res.ok) log("warn", "generation drain failed", { status: res.status });
}
