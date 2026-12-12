import Link from "next/link";
import { Suspense } from "react";
import { redirect } from "next/navigation";
import { currentTeacherId } from "@/lib/auth";
import { db } from "@/lib/db";
import { Card } from "@/components/ui";
import { TextStatusBadge } from "@/components/TextStatusBadge";

async function LectureList() {
  const teacherId = await currentTeacherId();
  if (!teacherId) redirect("/login");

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
      _count: { select: { participants: true } },
    },
  });

  if (lectures.length === 0) {
    return (
      <Card className="p-10 text-center">
        <p className="font-medium text-ink">No lectures yet</p>
        <p className="mt-1 text-sm text-ink-muted">Upload a PDF of your slides to get a join code for your class.</p>
      </Card>
    );
  }

  return (
    <ul className="grid gap-3">
      {lectures.map((lecture) => (
        <li key={lecture.id}>
          <Link href={`/teacher/lectures/${lecture.id}`}>
            <Card className="flex items-center justify-between gap-4 p-5 transition-colors hover:border-accent">
              <div>
                <p className="font-medium text-ink">{lecture.name}</p>
                <p className="mt-0.5 text-sm text-ink-muted">
                  {lecture.topic} · {lecture.pageCount} slides · {lecture._count.participants} joined
                </p>
              </div>
              <div className="flex items-center gap-3">
                <TextStatusBadge status={lecture.textStatus} />
                <span className="font-mono text-sm tracking-widest text-accent">{lecture.joinCode}</span>
              </div>
            </Card>
          </Link>
        </li>
      ))}
    </ul>
  );
}

export default function TeacherDashboard() {
  return (
    <>
      <div className="mb-8 flex items-center justify-between">
        <h1 className="text-2xl font-semibold text-ink">Your lectures</h1>
        <Link href="/teacher/upload" className="rounded-full bg-accent px-5 py-2.5 text-sm font-medium text-white hover:bg-accent-dark">
          Upload lecture
        </Link>
      </div>
      <Suspense fallback={<p className="text-sm text-ink-muted">Loading lectures…</p>}>
        <LectureList />
      </Suspense>
    </>
  );
}
