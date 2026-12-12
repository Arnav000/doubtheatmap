import "dotenv/config";
import { defineConfig } from "prisma/config";

// The schema lives at the repo root (prisma/) because both apps/web (Prisma)
// and services/ai (SQLAlchemy mirror) depend on it.
export default defineConfig({
  schema: "../../prisma/schema.prisma",
  migrations: {
    path: "../../prisma/migrations",
  },
  datasource: {
    url: process.env["DATABASE_URL"],
  },
});
