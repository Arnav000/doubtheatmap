import Link from "next/link";

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center px-6 py-16">
      <p className="font-mono text-xs uppercase tracking-[0.2em] text-accent">DoubtHeatmap</p>
      <h1 className="mt-3 text-4xl font-semibold tracking-tight text-ink">
        See where your lecture lost the room.
      </h1>
      <p className="mt-4 max-w-lg text-ink-muted">
        Students mark the parts of each slide that confused them. You see a heatmap of the class, and you decide
        what to explain again.
      </p>
      <div className="mt-10 flex flex-wrap gap-3">
        <Link href="/join" className="rounded-full bg-accent px-6 py-3 text-sm font-medium text-white hover:bg-accent-dark">
          I&apos;m a student: join a lecture
        </Link>
        <Link href="/login" className="rounded-full border border-line bg-surface px-6 py-3 text-sm font-medium text-ink hover:border-accent">
          I&apos;m a teacher
        </Link>
      </div>
    </main>
  );
}
