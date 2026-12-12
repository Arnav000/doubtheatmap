import { endSession } from "@/lib/auth";

// Unguarded on purpose: logging out must work with an expired or bad cookie.
export async function POST() {
  await endSession();
  return Response.json({ ok: true });
}
