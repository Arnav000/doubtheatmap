// Pure upload rules, shared by the route handlers and unit tests.

export const UPLOAD_FOLDER = "doubtheatmap";

/** Every teacher's uploads live under their own prefix. */
export function teacherUploadPrefix(teacherId: string): string {
  return `${UPLOAD_FOLDER}/${teacherId}/`;
}

/** What Cloudinary's Admin API reports for an uploaded asset. */
export interface AssetFacts {
  format: string | undefined;
  bytes: number | undefined;
  pages: number | undefined;
}

export interface UploadLimits {
  maxBytes: number;
  maxPages: number;
}

/** Returns a user-facing reason the asset is rejected, or null if it's fine. */
export function rejectAsset(asset: AssetFacts, limits: UploadLimits): string | null {
  if (asset.format !== "pdf") return "The file must be a PDF.";
  if (!asset.bytes || asset.bytes <= 0) return "The file is empty.";
  if (asset.bytes > limits.maxBytes) {
    return `The PDF is larger than ${Math.round(limits.maxBytes / (1024 * 1024))} MB.`;
  }
  if (!asset.pages || asset.pages < 1) return "The PDF has no pages.";
  if (asset.pages > limits.maxPages) return `The PDF has more than ${limits.maxPages} pages.`;
  return null;
}
