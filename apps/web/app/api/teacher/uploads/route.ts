import { handleUpload, type HandleUploadBody } from "@vercel/blob/client";
import { currentTeacherId } from "@/lib/auth";
import { env } from "@/lib/env";
import { unauthorized } from "@/lib/http";
import { log } from "@/lib/log";
import { allow, tooManyRequests } from "@/lib/rate-limit";
import { isTeacherPdfPath } from "@/lib/upload";

class Refused extends Error {
  constructor(readonly response: Response) {
    super("refused");
  }
}

/**
 * Token endpoint for browser-to-Blob uploads: the PDF never passes through a
 * function. There's no onUploadCompleted: the lectures route checks the blob
 * itself, and local dev can't receive Blob's callback.
 */
export async function POST(request: Request) {
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();

  let body: HandleUploadBody;
  try {
    body = (await request.json()) as HandleUploadBody;
  } catch {
    return Response.json({ error: "Invalid JSON body." }, { status: 400 });
  }

  try {
    const result = await handleUpload({
      body,
      request,
      onBeforeGenerateToken: async (pathname) => {
        if (!isTeacherPdfPath(pathname, teacherId)) {
          throw new Refused(Response.json({ error: "Upload not allowed." }, { status: 403 }));
        }
        const ok = await allow([{ key: `upload:teacher:${teacherId}`, max: 30, windowSeconds: 3600 }]);
        if (!ok) throw new Refused(tooManyRequests());
        return {
          allowedContentTypes: ["application/pdf"],
          maximumSizeInBytes: env.uploadLimits().maxBytes,
          addRandomSuffix: false,
        };
      },
    });
    return Response.json(result);
  } catch (error) {
    if (error instanceof Refused) return error.response;
    log("error", "blob upload token failed", { error: error instanceof Error ? error.message : "unknown" });
    return Response.json({ error: "Couldn't start the upload." }, { status: 400 });
  }
}
