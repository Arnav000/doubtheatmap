-- CreateEnum
CREATE TYPE "HotspotSource" AS ENUM ('organic', 'curated');

-- CreateTable
CREATE TABLE "Hotspot" (
    "id" UUID NOT NULL DEFAULT gen_random_uuid(),
    "slideId" UUID NOT NULL,
    "x" DOUBLE PRECISION NOT NULL,
    "y" DOUBLE PRECISION NOT NULL,
    "w" DOUBLE PRECISION NOT NULL,
    "h" DOUBLE PRECISION NOT NULL,
    "markCount" INTEGER NOT NULL,
    "uniqueStudents" INTEGER NOT NULL,
    "activeStudents" INTEGER NOT NULL,
    "gridSize" INTEGER NOT NULL,
    "source" "HotspotSource" NOT NULL DEFAULT 'organic',
    "createdAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "Hotspot_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "Hotspot_slideId_idx" ON "Hotspot"("slideId");

-- AddForeignKey
ALTER TABLE "Hotspot" ADD CONSTRAINT "Hotspot_slideId_fkey" FOREIGN KEY ("slideId") REFERENCES "Slide"("id") ON DELETE CASCADE ON UPDATE CASCADE;



-- Prisma can't express CHECK constraints, so this one is added by hand.
-- The bbox lies inside the slide (with a tiny allowance for float rounding of
-- cell edges like 5/12 + 7/12), and the counts are sane.
ALTER TABLE "Hotspot" ADD CONSTRAINT "Hotspot_bbox_check" CHECK (
    "x" >= 0 AND "y" >= 0 AND "w" > 0 AND "h" > 0
    AND "x" + "w" <= 1 + 1e-9 AND "y" + "h" <= 1 + 1e-9
    AND "uniqueStudents" > 0 AND "markCount" >= "uniqueStudents" AND "gridSize" > 0
);
