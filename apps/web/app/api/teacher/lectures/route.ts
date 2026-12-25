import { z } from "zod";
import { Prisma } from "@/lib/generated/prisma/client";
import { callAiService } from "@/lib/ai-service";
import { currentTeacherId } from "@/lib/auth";
import { BlobNotFoundError, del, head } from "@vercel/blob";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { parseJson, unauthorized } from "@/lib/http";
import { generateJoinCode } from "@/lib/join-code";
import { log } from "@/lib/log";
import { rejectBlob, teacherUploadPrefix } from "@/lib/upload";

export const maxDuration = 300;

const PREPARE_TIMEOUT_MS = 280_000;

export async function GET() {
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();

  const lectures = await db.lecture.findMany({
    where: { teacherId },
    orderBy: { createdAt: "desc" },
    select: {
      id: true,
      name: true,
      topic: true,
      joinCode: true,
      pageCount: true,
      textStatus: true,
      createdAt: true,
      _count: { select: { participants: true } },
    },
  });
  return Response.json({ lectures });
}

const CreateLecture = z.object({
  name: z.string().trim().min(1, "Enter a lecture name.").max(200),
  topic: z.string().trim().min(1, "Enter a topic.").max(200),
  pathname: z.string().min(1).max(300),
});

/** Called after the browser has uploaded the PDF straight to Vercel Blob. */
export async function POST(request: Request) {
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();

  const parsed = await parseJson(request, CreateLecture);
  if ("error" in parsed) return parsed.error;
  const { name, topic, pathname } = parsed.data;

  // The upload token fixed this prefix, so anything else wasn't for this teacher.
  if (!pathname.startsWith(teacherUploadPrefix(teacherId))) {
    return Response.json({ error: "Upload not found." }, { status: 404 });
  }

  let blob;
  try {
    blob = await head(pathname);
  } catch (error) {
    if (error instanceof BlobNotFoundError) return Response.json({ error: "Upload not found." }, { status: 404 });
    throw error;
  }

  const rejection = rejectBlob(blob, env.uploadLimits());
  if (rejection) {
    await discardBlob(blob.url);
    return Response.json({ error: rejection }, { status: 400 });
  }

  // Join codes are random; retry the rare collision against the unique index.
  let lecture: { id: string; joinCode: string } | null = null;
  for (let attempt = 0; attempt < 5 && !lecture; attempt++) {
    try {
      lecture = await db.lecture.create({
        data: { teacherId, name, topic, joinCode: generateJoinCode(), pdfUrl: blob.url, pageCount: 0 },
        select: { id: true, joinCode: true },
      });
    } catch (error) {
      const isUniqueViolation =
        error instanceof Prisma.PrismaClientKnownRequestError && error.code === "P2002";
      if (!isUniqueViolation) throw error;
      if (violatedIndex(error) === "Lecture_pdfUrl_key") {
        return Response.json({ error: "This upload was already used." }, { status: 409 });
      }
    }
  }
  if (!lecture) return Response.json({ error: "Could not create a join code. Try again." }, { status: 503 });

  // The AI service renders the pages and inserts the slides.
  const prepared = await callAiService(`/internal/lectures/${lecture.id}/prepare`, teacherId, {
    method: "POST",
    body: { maxPages: env.uploadLimits().maxPages },
    timeoutMs: PREPARE_TIMEOUT_MS,
  });
  if (prepared.ok) return Response.json({ lecture }, { status: 201 });

  await db.lecture.delete({ where: { id: lecture.id } });
  await discardBlob(blob.url);
  if (prepared.status === 422) {
    const { error } = (await prepared.json().catch(() => ({}))) as { error?: string };
    return Response.json({ error: error ?? "The PDF can't be used." }, { status: 400 });
  }
  return Response.json({ error: "Couldn't prepare the slides. Try again." }, { status: 503 });
}

/** The unique index a P2002 error hit. With a driver adapter, Prisma leaves
 * `meta.target` unset and keeps the database's own error here instead. */
function violatedIndex(error: Prisma.PrismaClientKnownRequestError): string | undefined {
  const meta = error.meta as
    | { driverAdapterError?: { cause?: { constraint?: { index?: string } } } }
    | undefined;
  return meta?.driverAdapterError?.cause?.constraint?.index;
}

async function discardBlob(url: string) {
  try {
    await del(url);
  } catch (error) {
    log("warn", "blob delete failed", { error: error instanceof Error ? error.name : "unknown" });
  }
}
