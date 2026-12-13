-- CreateEnum
CREATE TYPE "ContextMode" AS ENUM ('crop_only', 'crop_full', 'crop_full_neighbours');

-- CreateEnum
CREATE TYPE "JobStatus" AS ENUM ('queued', 'running', 'done', 'failed');

-- CreateEnum
CREATE TYPE "ContentStatus" AS ENUM ('draft', 'approved', 'rejected', 'failed');

-- CreateEnum
CREATE TYPE "Confidence" AS ENUM ('high', 'medium', 'low');

-- CreateEnum
CREATE TYPE "QuizSource" AS ENUM ('ai', 'teacher_transfer');

-- CreateTable
CREATE TABLE "GenerationJob" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "hotspotId" UUID NOT NULL,
    "contextMode" "ContextMode" NOT NULL,
    "model" TEXT NOT NULL,
    "promptVersion" TEXT NOT NULL,
    "cacheKey" TEXT NOT NULL,
    "status" "JobStatus" NOT NULL DEFAULT 'queued',
    "error" TEXT,
    "attempts" INTEGER NOT NULL DEFAULT 0,
    "lockedAt" TIMESTAMPTZ(3),
    "createdAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "startedAt" TIMESTAMPTZ(3),
    "finishedAt" TIMESTAMPTZ(3),

    CONSTRAINT "GenerationJob_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "Explanation" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "hotspotId" UUID NOT NULL,
    "jobId" UUID NOT NULL,
    "contextMode" "ContextMode" NOT NULL,
    "model" TEXT NOT NULL,
    "promptVersion" TEXT NOT NULL,
    "status" "ContentStatus" NOT NULL DEFAULT 'draft',
    "regionSummary" TEXT,
    "likelyConfusion" TEXT,
    "text" TEXT,
    "confidence" "Confidence",
    "needsTeacherAttention" BOOLEAN NOT NULL DEFAULT false,
    "rawOutput" TEXT NOT NULL,
    "error" TEXT,
    "tokensIn" INTEGER NOT NULL,
    "tokensOut" INTEGER NOT NULL,
    "costUsd" DECIMAL(10,6) NOT NULL,
    "latencyMs" INTEGER NOT NULL,
    "createdAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "Explanation_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "QuizItem" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "explanationId" UUID NOT NULL,
    "position" INTEGER NOT NULL,
    "question" TEXT NOT NULL,
    "options" JSONB NOT NULL,
    "answerIndex" INTEGER NOT NULL,
    "rationale" TEXT NOT NULL,
    "status" "ContentStatus" NOT NULL DEFAULT 'draft',
    "source" "QuizSource" NOT NULL DEFAULT 'ai',
    "createdAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "QuizItem_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "GenerationJob_status_createdAt_idx" ON "GenerationJob"("status", "createdAt");

-- CreateIndex
CREATE INDEX "GenerationJob_hotspotId_idx" ON "GenerationJob"("hotspotId");

-- CreateIndex
CREATE UNIQUE INDEX "Explanation_jobId_key" ON "Explanation"("jobId");

-- CreateIndex
CREATE INDEX "Explanation_hotspotId_idx" ON "Explanation"("hotspotId");

-- CreateIndex
CREATE UNIQUE INDEX "QuizItem_explanationId_position_key" ON "QuizItem"("explanationId", "position");

-- AddForeignKey
ALTER TABLE "GenerationJob" ADD CONSTRAINT "GenerationJob_hotspotId_fkey" FOREIGN KEY ("hotspotId") REFERENCES "Hotspot"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Explanation" ADD CONSTRAINT "Explanation_hotspotId_fkey" FOREIGN KEY ("hotspotId") REFERENCES "Hotspot"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "Explanation" ADD CONSTRAINT "Explanation_jobId_fkey" FOREIGN KEY ("jobId") REFERENCES "GenerationJob"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "QuizItem" ADD CONSTRAINT "QuizItem_explanationId_fkey" FOREIGN KEY ("explanationId") REFERENCES "Explanation"("id") ON DELETE CASCADE ON UPDATE CASCADE;



-- Hand-written: Prisma can't express partial indexes or CHECK constraints.

-- The same inputs are never generated twice: at most one live (not failed)
-- job per cache key. A failed job doesn't block a retry.
CREATE UNIQUE INDEX "GenerationJob_cacheKey_live_key" ON "GenerationJob"("cacheKey") WHERE "status" <> 'failed';

ALTER TABLE "GenerationJob" ADD CONSTRAINT "GenerationJob_attempts_check" CHECK ("attempts" >= 0);

ALTER TABLE "Explanation" ADD CONSTRAINT "Explanation_usage_check" CHECK (
    "tokensIn" >= 0 AND "tokensOut" >= 0 AND "costUsd" >= 0 AND "latencyMs" >= 0
);

-- A failed explanation has no content; any other has all of it.
ALTER TABLE "Explanation" ADD CONSTRAINT "Explanation_content_check" CHECK (
    ("status" = 'failed' AND "text" IS NULL)
    OR ("status" <> 'failed' AND "text" IS NOT NULL AND "regionSummary" IS NOT NULL
        AND "likelyConfusion" IS NOT NULL AND "confidence" IS NOT NULL)
);

ALTER TABLE "QuizItem" ADD CONSTRAINT "QuizItem_shape_check" CHECK (
    "answerIndex" BETWEEN 0 AND 3
    AND jsonb_typeof("options") = 'array' AND jsonb_array_length("options") = 4
);
