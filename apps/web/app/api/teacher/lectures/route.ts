import { z } from "zod";
import { Prisma } from "@/lib/generated/prisma/client";
import { currentTeacherId } from "@/lib/auth";
import { deleteAsset, fetchAssetFacts, slideImageUrl } from "@/lib/cloudinary";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { parseJson, unauthorized } from "@/lib/http";
import { generateJoinCode } from "@/lib/join-code";
import { rejectAsset, teacherUploadPrefix } from "@/lib/upload";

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
  publicId: z.string().min(1).max(300),
});

/** Called after the browser has uploaded the PDF straight to Cloudinary. */
export async function POST(request: Request) {
  const teacherId = await currentTeacherId();
  if (!teacherId) return unauthorized();

  const parsed = await parseJson(request, CreateLecture);
  if ("error" in parsed) return parsed.error;
  const { name, topic, publicId } = parsed.data;

  // The signed upload fixed this prefix, so anything else wasn't signed for
  // this teacher.
  if (!publicId.startsWith(teacherUploadPrefix(teacherId))) {
    return Response.json({ error: "Upload not found." }, { status: 404 });
  }

  const facts = await fetchAssetFacts(publicId);
  if (!facts) return Response.json({ error: "Upload not found." }, { status: 404 });

  const rejection = rejectAsset(facts, env.uploadLimits());
  if (rejection) {
    await deleteAsset(publicId);
    return Response.json({ error: rejection }, { status: 400 });
  }
  const pageCount = facts.pages!;

  // Join codes are random; retry the rare collision against the unique index.
  for (let attempt = 0; attempt < 5; attempt++) {
    try {
      const lecture = await db.lecture.create({
        data: {
          teacherId,
          name,
          topic,
          joinCode: generateJoinCode(),
          pdfPublicId: publicId,
          pageCount,
          slides: {
            createMany: {
              data: Array.from({ length: pageCount }, (_, i) => ({
                slideNumber: i + 1,
                imageUrl: slideImageUrl(publicId, i + 1),
              })),
            },
          },
        },
        select: { id: true, joinCode: true },
      });
      return Response.json({ lecture }, { status: 201 });
    } catch (error) {
      const isUniqueViolation =
        error instanceof Prisma.PrismaClientKnownRequestError && error.code === "P2002";
      if (!isUniqueViolation) throw error;
      const target = String((error.meta as { target?: unknown } | undefined)?.target ?? "");
      if (target.includes("pdfPublicId")) {
        return Response.json({ error: "This upload was already used." }, { status: 409 });
      }
    }
  }
  return Response.json({ error: "Could not create a join code. Try again." }, { status: 503 });
}
