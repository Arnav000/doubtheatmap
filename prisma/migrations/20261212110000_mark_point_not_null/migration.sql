-- A CHECK passes when it evaluates to NULL, so the first version let a region
-- mark with a missing x or y through. Require the point explicitly.
ALTER TABLE "ConfusionMark" DROP CONSTRAINT "ConfusionMark_point_check";
ALTER TABLE "ConfusionMark" ADD CONSTRAINT "ConfusionMark_point_check" CHECK (
    ("wholeSlide" AND "x" IS NULL AND "y" IS NULL)
    OR (NOT "wholeSlide" AND "x" IS NOT NULL AND "y" IS NOT NULL
        AND "x" BETWEEN 0 AND 1 AND "y" BETWEEN 0 AND 1)
);
