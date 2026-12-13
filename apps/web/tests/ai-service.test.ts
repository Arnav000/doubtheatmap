import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));
const { callAiService } = await import("@/lib/ai-service");

const SECRET = "test-internal-secret-at-least-32-characters";
const TEACHER = "11111111-1111-4111-8111-111111111111";

function stubFetch(impl: (url: string, init: RequestInit) => Promise<Response>) {
  const fn = vi.fn(impl);
  vi.stubGlobal("fetch", fn);
  return fn;
}

describe("callAiService", () => {
  beforeEach(() => {
    vi.stubEnv("AI_SERVICE_URL", "http://ai.internal:8000/");
    vi.stubEnv("INTERNAL_SECRET", SECRET);
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("sends the secret and teacher id and passes a success through", async () => {
    const fetch = stubFetch(async () => Response.json({ grid: 12 }));
    const res = await callAiService("/internal/lectures/x/hotspots?grid=12", TEACHER);
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ grid: 12 });
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe("http://ai.internal:8000/internal/lectures/x/hotspots?grid=12");
    expect(init.headers).toMatchObject({ "X-Internal-Secret": SECRET, "X-Teacher-Id": TEACHER });
  });

  it("sends a fresh request id and logs the call under it, as one JSON line", async () => {
    const out = vi.spyOn(console, "log").mockImplementation(() => {});
    const fetch = stubFetch(async () => Response.json({}));
    await callAiService("/internal/lectures/x/hotspots?grid=12", TEACHER);
    await callAiService("/internal/lectures/x/hotspots?grid=12", TEACHER);
    const ids = fetch.mock.calls.map(([, init]) => (init.headers as Record<string, string>)["X-Request-Id"]);
    expect(ids[0]).toMatch(/^[0-9a-f-]{36}$/);
    expect(ids[1]).not.toBe(ids[0]);
    const line = JSON.parse(out.mock.calls[0][0] as string);
    expect(line).toMatchObject({
      level: "info",
      msg: "ai service call",
      request_id: ids[0],
      path: "/internal/lectures/x/hotspots",
      status: 200,
    });
  });

  it("passes a CSV download through, never cached", async () => {
    vi.spyOn(console, "log").mockImplementation(() => {});
    stubFetch(
      async () =>
        new Response("student,arm\nS001,control\n", {
          headers: { "content-type": "text/csv; charset=utf-8", "content-disposition": 'attachment; filename="l.csv"' },
        }),
    );
    const res = await callAiService("/internal/lectures/x/export.csv", TEACHER);
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("text/csv; charset=utf-8");
    expect(res.headers.get("content-disposition")).toBe('attachment; filename="l.csv"');
    expect(res.headers.get("cache-control")).toBe("private, no-store");
    expect(await res.text()).toBe("student,arm\nS001,control\n");
  });

  it("sends a JSON body on POST", async () => {
    const fetch = stubFetch(async () => Response.json([], { status: 201 }));
    const res = await callAiService("/p", TEACHER, { method: "POST", body: { slideNumber: 1 } });
    expect(res.status).toBe(201);
    const init = fetch.mock.calls[0][1];
    expect(init.method).toBe("POST");
    expect(init.body).toBe('{"slideNumber":1}');
  });

  it("reshapes FastAPI errors and keeps 404 and 409", async () => {
    stubFetch(async () => Response.json({ detail: "That hotspot changed." }, { status: 409 }));
    const res = await callAiService("/p", TEACHER);
    expect(res.status).toBe(409);
    expect(await res.json()).toEqual({ error: "That hotspot changed." });
  });

  it("never tells the browser about a rejected secret", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    stubFetch(async () => Response.json({ detail: "Unauthorized" }, { status: 401 }));
    const res = await callAiService("/p", TEACHER);
    expect(res.status).toBe(502);
    expect((await res.json()).error).not.toMatch(/secret/i);
  });

  it("returns 502 when the service is down and 503 when it isn't configured", async () => {
    stubFetch(async () => {
      throw new TypeError("fetch failed");
    });
    expect((await callAiService("/p", TEACHER)).status).toBe(502);

    vi.stubEnv("AI_SERVICE_URL", "");
    expect((await callAiService("/p", TEACHER)).status).toBe(503);
  });
});
