-- Slides move from Cloudinary to Vercel Blob, and the text-extraction worker is
-- gone: slides are prepared during the upload request (D-053).
ALTER TABLE "Lecture" RENAME COLUMN "pdfPublicId" TO "pdfUrl";
ALTER INDEX "Lecture_pdfPublicId_key" RENAME TO "Lecture_pdfUrl_key";
ALTER TABLE "Lecture" DROP COLUMN "textAttempts",
DROP COLUMN "textLockedAt";
