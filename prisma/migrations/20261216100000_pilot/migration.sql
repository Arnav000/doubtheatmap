-- CreateEnum
CREATE TYPE "Arm" AS ENUM ('treatment', 'control', 'open');

-- AlterTable
ALTER TABLE "Lecture" ADD COLUMN     "holdout" BOOLEAN NOT NULL DEFAULT false;

-- CreateTable
CREATE TABLE "ExplanationView" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "participantId" UUID NOT NULL,
    "explanationId" UUID NOT NULL,
    "arm" "Arm" NOT NULL,
    "createdAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "ExplanationView_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "QuizAttempt" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "participantId" UUID NOT NULL,
    "quizItemId" UUID NOT NULL,
    "chosenIndex" INTEGER NOT NULL,
    "correct" BOOLEAN NOT NULL,
    "arm" "Arm" NOT NULL,
    "createdAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "QuizAttempt_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "HelpfulVote" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "participantId" UUID NOT NULL,
    "explanationId" UUID NOT NULL,
    "helpful" BOOLEAN NOT NULL,
    "createdAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "HelpfulVote_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "StillConfused" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "participantId" UUID NOT NULL,
    "explanationId" UUID NOT NULL,
    "arm" "Arm" NOT NULL,
    "createdAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "StillConfused_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "ExplanationView_explanationId_idx" ON "ExplanationView"("explanationId");

-- CreateIndex
CREATE UNIQUE INDEX "ExplanationView_participantId_explanationId_key" ON "ExplanationView"("participantId", "explanationId");

-- CreateIndex
CREATE INDEX "QuizAttempt_quizItemId_idx" ON "QuizAttempt"("quizItemId");

-- CreateIndex
CREATE UNIQUE INDEX "QuizAttempt_participantId_quizItemId_key" ON "QuizAttempt"("participantId", "quizItemId");

-- CreateIndex
CREATE INDEX "HelpfulVote_explanationId_idx" ON "HelpfulVote"("explanationId");

-- CreateIndex
CREATE UNIQUE INDEX "HelpfulVote_participantId_explanationId_key" ON "HelpfulVote"("participantId", "explanationId");

-- CreateIndex
CREATE INDEX "StillConfused_explanationId_idx" ON "StillConfused"("explanationId");

-- CreateIndex
CREATE UNIQUE INDEX "StillConfused_participantId_explanationId_key" ON "StillConfused"("participantId", "explanationId");

-- AddForeignKey
ALTER TABLE "ExplanationView" ADD CONSTRAINT "ExplanationView_participantId_fkey" FOREIGN KEY ("participantId") REFERENCES "Participant"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ExplanationView" ADD CONSTRAINT "ExplanationView_explanationId_fkey" FOREIGN KEY ("explanationId") REFERENCES "Explanation"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "QuizAttempt" ADD CONSTRAINT "QuizAttempt_participantId_fkey" FOREIGN KEY ("participantId") REFERENCES "Participant"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "QuizAttempt" ADD CONSTRAINT "QuizAttempt_quizItemId_fkey" FOREIGN KEY ("quizItemId") REFERENCES "QuizItem"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "HelpfulVote" ADD CONSTRAINT "HelpfulVote_participantId_fkey" FOREIGN KEY ("participantId") REFERENCES "Participant"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "HelpfulVote" ADD CONSTRAINT "HelpfulVote_explanationId_fkey" FOREIGN KEY ("explanationId") REFERENCES "Explanation"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "StillConfused" ADD CONSTRAINT "StillConfused_participantId_fkey" FOREIGN KEY ("participantId") REFERENCES "Participant"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "StillConfused" ADD CONSTRAINT "StillConfused_explanationId_fkey" FOREIGN KEY ("explanationId") REFERENCES "Explanation"("id") ON DELETE CASCADE ON UPDATE CASCADE;


-- Hand-written (Prisma can't express these).

-- An answer picks one of the 4 options.
ALTER TABLE "QuizAttempt" ADD CONSTRAINT "QuizAttempt_choice_check" CHECK ("chosenIndex" BETWEEN 0 AND 3);

-- The AI's questions sit at positions 0 and 1; the teacher's transfer
-- question, at most one per explanation, sits at position 2 (D-045).
ALTER TABLE "QuizItem" ADD CONSTRAINT "QuizItem_transfer_position_check"
  CHECK (("source" = 'teacher_transfer') = ("position" = 2));
