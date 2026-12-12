import { randomUUID } from "node:crypto";
import { currentTeacherId } from "@/lib/auth";
import { signPdfUpload } from "@/lib/cloudinary";
import { env } from "@/lib/env";
import { unauthorized } from "@/lib/http";
import { allow, tooManyRequests } from "@/lib/rate-limit";
import { teacherUploadPrefix } from "@/lib/upload";

export async function POST() {
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();

  const ok = await allow([{ key: `upload:teacher:${teacherId}`, max: 30, windowSeconds: 3600 }]);
  if (!ok) return tooManyRequests();

  const publicId = `${teacherUploadPrefix(teacherId)}${randomUUID()}`;
  return Response.json({ publicId, maxBytes: env.uploadLimits().maxBytes, ...signPdfUpload(publicId) });
}
