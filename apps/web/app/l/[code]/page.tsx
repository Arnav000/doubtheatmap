import { Suspense } from "react";
import { redirect } from "next/navigation";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { normaliseJoinCode } from "@/lib/join-code";
import { listMarks } from "@/lib/marks";
import { currentParticipantId } from "@/lib/participant";
import { listPublished } from "@/lib/study";
import { SlideViewer } from "@/components/SlideViewer";

async function StudentLecture({ params }: { params: Promise<{ code: string }> }) {
  const code = normaliseJoinCode((await params).code);
  const lecture = await db.lecture.findUnique({
    where: { joinCode: code },
    select: {
      id: true,
      name: true,
      currentSlide: true,
      holdout: true,
      slides: { orderBy: { slideNumber: "asc" }, select: { id: true, slideNumber: true, imageUrl: true } },
    },
  });

  // Slides are only shown to students who joined through /join and hold this
  // lecture's signed participant cookie.
  const participantId = lecture ? await currentParticipantId(lecture.id) : null;
  if (!lecture || !participantId) redirect(`/join?code=${encodeURIComponent(code)}`);

  // Restored from the server on every load, so a reload shows what was saved.
  const marks = await listMarks(db, participantId);
  const explainEnabled = env.aiExplainEnabled();
  // Where the published explanations are (never their content: that is fetched per student, per arm).
  const regions = explainEnabled
    ? (await listPublished(db, lecture.id)).map(({ id, slideNumber, bbox }) => ({ id, slideNumber, bbox }))
    : [];

  return (
    <SlideViewer
      code={code}
      lectureName={lecture.name}
      slides={lecture.slides}
      initialMarks={marks}
      initialLiveSlide={lecture.currentSlide}
      initialRegions={regions}
      explainEnabled={explainEnabled}
      studyNotice={explainEnabled && lecture.holdout}
    />
  );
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
