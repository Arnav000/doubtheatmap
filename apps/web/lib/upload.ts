// Pure upload rules, shared by the route handlers and unit tests.

export const UPLOAD_FOLDER = "uploads";

/** Every teacher's uploads live under their own prefix. */
export function teacherUploadPrefix(teacherId: string): string {
  return `${UPLOAD_FOLDER}/${teacherId}/`;
}

/** Whether a client may upload to this pathname: the teacher's own prefix, a .pdf name. */
export function isTeacherPdfPath(pathname: string, teacherId: string): boolean {
  return pathname.startsWith(teacherUploadPrefix(teacherId)) && pathname.endsWith(".pdf") && !pathname.includes("..");
}

/** What Vercel Blob's head() reports for an uploaded file. */
export interface BlobFacts {
  contentType: string | undefined;
  size: number | undefined;
}

export interface UploadLimits {
  maxBytes: number;
  maxPages: number;
}

/** Returns a user-facing reason the file is rejected, or null if it's fine.
 * The page count is checked later by the AI service. */
export function rejectBlob(blob: BlobFacts, limits: Pick<UploadLimits, "maxBytes">): string | null {
  if (blob.contentType !== "application/pdf") return "The file must be a PDF.";
  if (!blob.size || blob.size <= 0) return "The file is empty.";
  if (blob.size > limits.maxBytes) {
    return `The PDF is larger than ${Math.round(limits.maxBytes / (1024 * 1024))} MB.`;
  }
  return null;
}
