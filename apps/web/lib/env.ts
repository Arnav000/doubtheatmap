// Reads env vars on first use (not at import), so `next build` and unit tests
// don't need production secrets present.
function required(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`Missing required env var ${name}`);
  return value;
}

function intOr(name: string, fallback: number): number {
  const raw = process.env[name];
  if (!raw) return fallback;
  const parsed = Number(raw);
  if (!Number.isInteger(parsed) || parsed <= 0) {
    throw new Error(`Env var ${name} must be a positive integer`);
  }
  return parsed;
}

export const env = {
  databaseUrl: () => required("DATABASE_URL"),
  sessionSecret: () => required("SESSION_SECRET"),
  participantSecret: () => required("PARTICIPANT_SECRET"),
  cloudinary: () => ({
    cloudName: required("CLOUDINARY_CLOUD_NAME"),
    apiKey: required("CLOUDINARY_API_KEY"),
    apiSecret: required("CLOUDINARY_API_SECRET"),
    /** Only the end-to-end test sets this, to a local fake of Cloudinary's API. */
    apiPrefix: process.env.CLOUDINARY_API_PREFIX?.replace(/\/+$/, "") || "https://api.cloudinary.com",
  }),
  /** The AI service, or null when it isn't configured (hotspots then show as unavailable). */
  aiService: () => {
    const url = process.env.AI_SERVICE_URL;
    const secret = process.env.INTERNAL_SECRET;
    return url && secret ? { url: url.replace(/\/+$/, ""), secret } : null;
  },
  /** Feature flag for every AI behaviour. Off by default; the heatmap works without it. */
  aiExplainEnabled: () => process.env.AI_EXPLAIN_ENABLED === "true",
  uploadLimits: () => ({
    maxBytes: intOr("UPLOAD_MAX_BYTES", 20 * 1024 * 1024),
    maxPages: intOr("UPLOAD_MAX_PAGES", 150),
  }),
};
