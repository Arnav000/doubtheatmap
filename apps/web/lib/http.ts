import type { z } from "zod";

/** Parses a JSON body against a schema; returns the data or a 400 Response. */
export async function parseJson<T>(
  request: Request,
  schema: z.ZodType<T>,
): Promise<{ data: T } | { error: Response }> {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return { error: Response.json({ error: "Invalid JSON body." }, { status: 400 }) };
  }
  const parsed = schema.safeParse(body);
  if (!parsed.success) {
    const message = parsed.error.issues[0]?.message ?? "Invalid request.";
    return { error: Response.json({ error: message }, { status: 400 }) };
  }
  return { data: parsed.data };
}

export const unauthorized = () => Response.json({ error: "Unauthorized" }, { status: 401 });
export const notFound = (what = "Not found") => Response.json({ error: what }, { status: 404 });
