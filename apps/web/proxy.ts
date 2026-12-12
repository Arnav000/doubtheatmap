import { NextResponse, type NextRequest } from "next/server";
import { SESSION_COOKIE, verifySession } from "@/lib/tokens";

// First line of defence for teacher pages and APIs. Each route handler and
// page also checks the session itself (lib/auth.ts currentTeacherId), so a
// matcher mistake here can't expose data on its own.
export async function proxy(request: NextRequest) {
  const token = request.cookies.get(SESSION_COOKIE)?.value;
  const secret = process.env.SESSION_SECRET;
  const session = token && secret ? await verifySession(token, secret) : null;
  if (session) return NextResponse.next();

  if (request.nextUrl.pathname.startsWith("/api/")) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  const login = new URL("/login", request.url);
  login.searchParams.set("next", request.nextUrl.pathname);
  return NextResponse.redirect(login);
}

export const config = {
  matcher: ["/teacher/:path*", "/api/teacher/:path*"],
};
