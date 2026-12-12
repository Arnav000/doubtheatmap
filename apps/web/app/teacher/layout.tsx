import Link from "next/link";
import { Suspense } from "react";
import { redirect } from "next/navigation";
import { currentTeacherId } from "@/lib/auth";
import { db } from "@/lib/db";
import { LogoutButton } from "@/components/LogoutButton";

async function TeacherName() {
  const teacherId = await currentTeacherId();
  if (!teacherId) redirect("/login");
  const teacher = await db.teacher.findUnique({ where: { id: teacherId }, select: { name: true } });
  if (!teacher) redirect("/login");
  return <span className="text-sm text-ink-muted">{teacher.name}</span>;
}

export default function TeacherLayout({ children }: LayoutProps<"/teacher">) {
  return (
    <div className="flex flex-1 flex-col">
      <header className="border-b border-line bg-surface">
        <div className="mx-auto flex w-full max-w-5xl items-center justify-between px-6 py-3">
          <Link href="/teacher" className="font-mono text-xs uppercase tracking-[0.2em] text-accent">
            DoubtHeatmap
          </Link>
          <div className="flex items-center gap-4">
            <Suspense fallback={<span className="text-sm text-ink-faint">…</span>}>
              <TeacherName />
            </Suspense>
            <LogoutButton />
          </div>
        </div>
      </header>
      <main className="mx-auto w-full max-w-5xl flex-1 px-6 py-10">{children}</main>
    </div>
  );
}
