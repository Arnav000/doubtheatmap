import { z } from "zod";
import { db } from "@/lib/db";
import { checkPassword, startSession } from "@/lib/auth";
import { parseJson } from "@/lib/http";
import { allow, clientIp, tooManyRequests } from "@/lib/rate-limit";

const Login = z.object({
  email: z.string().trim().toLowerCase().min(1, "Enter your email."),
  password: z.string().min(1, "Enter your password.").max(200),
});

export async function POST(request: Request) {
  const parsed = await parseJson(request, Login);
  if ("error" in parsed) return parsed.error;
  const { email, password } = parsed.data;

  const ok = await allow([
    { key: `login:ip:${clientIp(request.headers)}`, max: 30, windowSeconds: 600 },
    { key: `login:email:${email}`, max: 10, windowSeconds: 600 },
  ]);
  if (!ok) return tooManyRequests();

  const teacher = await db.teacher.findUnique({
    where: { email },
    select: { id: true, passwordHash: true },
  });
  const valid = await checkPassword(password, teacher?.passwordHash ?? null);
  if (!teacher || !valid) {
    return Response.json({ error: "Incorrect email or password." }, { status: 401 });
  }

  await startSession(teacher.id);
  return Response.json({ ok: true });
}
