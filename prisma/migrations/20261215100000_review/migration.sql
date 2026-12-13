
-- CreateEnum
CREATE TYPE "ReviewActionType" AS ENUM ('approve', 'edit_approve', 'reject', 'regenerate');

-- CreateEnum
CREATE TYPE "RejectReason" AS ENUM ('wrong', 'off_region', 'too_vague', 'too_advanced', 'other');

-- CreateTable
CREATE TABLE "ReviewAction" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "teacherId" UUID NOT NULL,
    "explanationId" UUID,
    "quizItemId" UUID,
    "action" "ReviewActionType" NOT NULL,
    "rejectReason" "RejectReason",
    "beforeText" TEXT,
    "afterText" TEXT,
    "editDistance" DOUBLE PRECISION,
    "createdAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "ReviewAction_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "ReviewAction_explanationId_idx" ON "ReviewAction"("explanationId");

-- CreateIndex
CREATE INDEX "ReviewAction_quizItemId_idx" ON "ReviewAction"("quizItemId");

-- AddForeignKey
ALTER TABLE "ReviewAction" ADD CONSTRAINT "ReviewAction_teacherId_fkey" FOREIGN KEY ("teacherId") REFERENCES "Teacher"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ReviewAction" ADD CONSTRAINT "ReviewAction_explanationId_fkey" FOREIGN KEY ("explanationId") REFERENCES "Explanation"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ReviewAction" ADD CONSTRAINT "ReviewAction_quizItemId_fkey" FOREIGN KEY ("quizItemId") REFERENCES "QuizItem"("id") ON DELETE CASCADE ON UPDATE CASCADE;


-- Hand-written (Prisma can't express these).

-- At most one approved explanation per hotspot snapshot.
CREATE UNIQUE INDEX "Explanation_one_approved_per_hotspot" ON "Explanation"("hotspotId") WHERE "status" = 'approved';

ALTER TABLE "ReviewAction" ADD CONSTRAINT "ReviewAction_target_check"
  CHECK (num_nonnulls("explanationId", "quizItemId") = 1);
ALTER TABLE "ReviewAction" ADD CONSTRAINT "ReviewAction_reason_check"
  CHECK (("action" = 'reject') = ("rejectReason" IS NOT NULL));
ALTER TABLE "ReviewAction" ADD CONSTRAINT "ReviewAction_edit_check"
  CHECK (
    ("action" = 'edit_approve'
      AND "beforeText" IS NOT NULL AND "afterText" IS NOT NULL
      AND "editDistance" IS NOT NULL AND "editDistance" BETWEEN 0 AND 1)
    OR ("action" <> 'edit_approve'
      AND "beforeText" IS NULL AND "afterText" IS NULL AND "editDistance" IS NULL)
  );
