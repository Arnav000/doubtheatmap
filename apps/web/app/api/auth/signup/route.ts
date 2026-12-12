import { z } from "zod";
import { db } from "@/lib/db";
import { hashPassword, startSession } from "@/lib/auth";
import { parseJson } from "@/lib/http";
import { allow, clientIp, tooManyRequests } from "@/lib/rate-limit";

const Signup = z.object({
  name: z.string().trim().min(1, "Enter your name.").max(100),
  email: z.string().trim().toLowerCase().pipe(z.email("Enter a valid email address.")),
  password: z.string().min(10, "Use at least 10 characters.").max(200),
});

export async function POST(request: Request) {
  const ok = await allow([{ key: `signup:ip:${clientIp(request.headers)}`, max: 10, windowSeconds: 3600 }]);
  if (!ok) return tooManyRequests();

  const parsed = await parseJson(request, Signup);
  if ("error" in parsed) return parsed.error;
  const { name, email, password } = parsed.data;

  const existing = await db.teacher.findUnique({ where: { email }, select: { id: true } });
  if (existing) {
    return Response.json({ error: "An account with this email already exists." }, { status: 409 });
  }

  const teacher = await db.teacher.create({
    data: { name, email, passwordHash: await hashPassword(password) },
    select: { id: true },
  });
  await startSession(teacher.id);
  return Response.json({ ok: true }, { status: 201 });
}
