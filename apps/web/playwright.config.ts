import { defineConfig, devices } from "@playwright/test";

// One end-to-end test of the whole product with the AI faked (SPEC Phase 7).
// It starts three servers: the built Next.js app, the real AI service with a
// fake model (services/ai/tests/e2e_server.py) and a fake Cloudinary API.
// Needs `npm run build` first and a migrated database in E2E_DATABASE_URL.
const DATABASE_URL = process.env.E2E_DATABASE_URL ?? process.env.DATABASE_URL ?? "";
const INTERNAL_SECRET = "e2e-internal-secret-not-for-production-use";
const PYTHON = process.env.E2E_PYTHON ?? "python";

export default defineConfig({
  testDir: "e2e",
  timeout: 120_000,
  retries: 0,
  workers: 1,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: "http://localhost:3100",
    ...devices["Desktop Chrome"],
    trace: "retain-on-failure",
    ignoreHTTPSErrors: true, // the fake Cloudinary's self-signed certificate
  },
  webServer: [
    {
      command: "node e2e/fake-cloudinary.mjs",
      url: "https://127.0.0.1:4010/health",
      ignoreHTTPSErrors: true,
      reuseExistingServer: false,
    },
    {
      command: `${PYTHON} -m tests.e2e_server`,
      cwd: "../../services/ai",
      port: 8100,
      reuseExistingServer: false,
      env: { DATABASE_URL, INTERNAL_SECRET, PORT: "8100" },
    },
    {
      command: "npx next start -p 3100",
      port: 3100,
      timeout: 120_000,
      reuseExistingServer: false,
      env: {
        DATABASE_URL,
        INTERNAL_SECRET,
        AI_SERVICE_URL: "http://127.0.0.1:8100",
        AI_EXPLAIN_ENABLED: "true",
        SESSION_SECRET: "e2e-session-secret-not-for-production-use",
        PARTICIPANT_SECRET: "e2e-participant-secret-not-for-production-use",
        CLOUDINARY_CLOUD_NAME: "e2e",
        CLOUDINARY_API_KEY: "e2e",
        CLOUDINARY_API_SECRET: "e2e-cloudinary-secret",
        CLOUDINARY_API_PREFIX: "https://127.0.0.1:4010",
        // This process only: trust the fake Cloudinary's self-signed certificate.
        NODE_TLS_REJECT_UNAUTHORIZED: "0",
      },
    },
  ],
});
