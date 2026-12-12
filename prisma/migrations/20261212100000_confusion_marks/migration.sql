-- CreateTable
CREATE TABLE "ConfusionMark" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "slideId" UUID NOT NULL,
    "participantId" UUID NOT NULL,
    "x" DOUBLE PRECISION,
    "y" DOUBLE PRECISION,
    "wholeSlide" BOOLEAN NOT NULL DEFAULT false,
    "createdAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "ConfusionMark_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "ConfusionMark_slideId_idx" ON "ConfusionMark"("slideId");

-- CreateIndex
CREATE INDEX "ConfusionMark_participantId_slideId_idx" ON "ConfusionMark"("participantId", "slideId");

-- AddForeignKey
ALTER TABLE "ConfusionMark" ADD CONSTRAINT "ConfusionMark_slideId_fkey" FOREIGN KEY ("slideId") REFERENCES "Slide"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "ConfusionMark" ADD CONSTRAINT "ConfusionMark_participantId_fkey" FOREIGN KEY ("participantId") REFERENCES "Participant"("id") ON DELETE CASCADE ON UPDATE CASCADE;


-- Prisma can't express CHECK constraints, so this one is added by hand.
-- A region mark has a point inside the slide; a whole-slide mark has none.
ALTER TABLE "ConfusionMark" ADD CONSTRAINT "ConfusionMark_point_check" CHECK (
    ("wholeSlide" AND "x" IS NULL AND "y" IS NULL)
    OR (NOT "wholeSlide" AND "x" BETWEEN 0 AND 1 AND "y" BETWEEN 0 AND 1)
);
