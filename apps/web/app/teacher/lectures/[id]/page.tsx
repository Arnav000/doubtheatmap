import { Suspense } from "react";
import Link from "next/link";
import { headers } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { currentTeacherId } from "@/lib/auth";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { isUuid } from "@/lib/paths";
import { Card } from "@/components/ui";
import { TextStatusBadge } from "@/components/TextStatusBadge";
import { RefreshWhile } from "@/components/RefreshWhile";
import { JoinQr } from "@/components/JoinQr";
import { LiveHeatmap } from "@/components/LiveHeatmap";
import { ExplanationDrafts } from "@/components/ExplanationDrafts";
import { StudySwitch } from "@/components/StudySwitch";
import { lectureHasViews } from "@/lib/study";

/** This site's origin as the browser reached it, for the join QR code. */
async function requestOrigin(): Promise<string> {
  const h = await headers();
  const host = h.get("x-forwarded-host") ?? h.get("host") ?? "localhost:3000";
  const proto = h.get("x-forwarded-proto") ?? (host.startsWith("localhost") ? "http" : "https");
  return `${proto}://${host}`;
}

/** The start of a slide's text. Its card shows two lines, about 110 characters at the widest. */
const preview = (text: string) => Array.from(text).slice(0, 200).join("");

async function LectureDetail({ params }: { params: Promise<{ id: string }> }) {
  const teacherId = await currentTeacherId();
  if (!teacherId) redirect("/login");
  const { id } = await params;
  if (!isUuid(id)) notFound();

  const lecture = await db.lecture.findFirst({
    where: { id, teacherId },
    select: {
      name: true,
      topic: true,
      joinCode: true,
      textStatus: true,
      textError: true,
      holdout: true,
      slides: {
        orderBy: { slideNumber: "asc" },
        select: { id: true, slideNumber: true, imageUrl: true, text: true },
      },
    },
  });
  if (!lecture) notFound();

  const joinUrl = `${await requestOrigin()}/join?code=${lecture.joinCode}`;
  const extracting = lecture.textStatus === "pending" || lecture.textStatus === "running";
  return (
    <>
      <RefreshWhile active={extracting} />
      <div className="mb-8 flex flex-wrap items-start justify-between gap-6">
        <div>
          <h1 className="text-2xl font-semibold text-ink">{lecture.name}</h1>
          <p className="mt-1 text-sm text-ink-muted">
            {lecture.topic} · {lecture.slides.length} slides
          </p>
          <div className="mt-3">
            <TextStatusBadge status={lecture.textStatus} />
          </div>
          {lecture.textStatus === "failed" && lecture.textError && (
            <p className="mt-2 text-xs text-danger">{lecture.textError}</p>
          )}
        </div>
        <Card className="flex items-center gap-5 px-5 py-4">
          <JoinQr url={joinUrl} />
          <div>
            <p className="text-xs uppercase tracking-[0.2em] text-ink-muted">Join code</p>
            <p className="mt-1 font-mono text-3xl tracking-[0.3em] text-accent">{lecture.joinCode}</p>
            <p className="mt-1 text-xs text-ink-faint">Scan, or go to /join</p>
          </div>
        </Card>
      </div>

      {lecture.slides.length > 0 && (
        <LiveHeatmap
          lectureId={id}
          explainEnabled={env.aiExplainEnabled()}
          slides={lecture.slides.map(({ slideNumber, imageUrl }) => ({ slideNumber, imageUrl }))}
        />
      )}

      {lecture.slides.length > 0 && env.aiExplainEnabled() && (
        <>
          <p className="mb-3 text-sm">
            <Link href={`/teacher/lectures/${id}/dashboard`} className="text-accent">
              Pilot dashboard and data export →
            </Link>
          </p>
          <StudySwitch lectureId={id} initialHoldout={lecture.holdout} locked={await lectureHasViews(db, id)} />
          <ExplanationDrafts lectureId={id} initialStudy={lecture.holdout} />
        </>
      )}

      <h2 className="mb-3 text-xs font-medium uppercase tracking-[0.15em] text-ink-muted">Slides and their text</h2>

      <ul className="grid grid-cols-2 gap-4 sm:grid-cols-3">
        {lecture.slides.map((slide) => (
          <li key={slide.id}>
            <Card className="overflow-hidden">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={slide.imageUrl} alt={`Slide ${slide.slideNumber}`} loading="lazy" className="w-full border-b border-line" />
              <div className="px-3 py-2">
                <p className="text-xs font-medium text-ink">Slide {slide.slideNumber}</p>
                <p className="mt-0.5 line-clamp-2 text-xs text-ink-faint">
                  {slide.text === null ? "Text not read yet" : preview(slide.text) || "No text on this slide"}
                </p>
              </div>
            </Card>
          </li>
        ))}
      </ul>
    </>
  );
}

export default function LecturePage({ params }: PageProps<"/teacher/lectures/[id]">) {
  return (
    <Suspense fallback={<p className="text-sm text-ink-muted">Loading lecture…</p>}>
      <LectureDetail params={params} />
    </Suspense>
  );
}
