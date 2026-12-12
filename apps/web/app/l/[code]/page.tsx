import { Suspense } from "react";
import { redirect } from "next/navigation";
import { db } from "@/lib/db";
import { normaliseJoinCode } from "@/lib/join-code";
import { currentParticipantId } from "@/lib/participant";
import { SlideViewer } from "@/components/SlideViewer";

async function StudentLecture({ params }: { params: Promise<{ code: string }> }) {
  const code = normaliseJoinCode((await params).code);
  const lecture = await db.lecture.findUnique({
    where: { joinCode: code },
    select: {
      id: true,
      name: true,
      slides: { orderBy: { slideNumber: "asc" }, select: { id: true, slideNumber: true, imageUrl: true } },
    },
  });

  // Slides are only shown to students who joined through /join and hold this
  // lecture's signed participant cookie.
  const participantId = lecture ? await currentParticipantId(lecture.id) : null;
  if (!lecture || !participantId) redirect(`/join?code=${encodeURIComponent(code)}`);

  return <SlideViewer lectureName={lecture.name} slides={lecture.slides} />;
}

export default function StudentLecturePage({ params }: PageProps<"/l/[code]">) {
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col px-4 py-8">
      <Suspense fallback={<p className="text-center text-sm text-ink-muted">Loading slides…</p>}>
        <StudentLecture params={params} />
      </Suspense>
    </main>
  );
}
