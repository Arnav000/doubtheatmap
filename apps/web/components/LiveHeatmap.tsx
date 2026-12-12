"use client";

import { useCallback, useEffect, useState } from "react";
import { DEFAULT_GRID, GRID_SIZES, heatColor } from "@/lib/heatmap";
import type { LectureHeatmap } from "@/lib/heatmap-data";
import { Card } from "@/components/ui";

const REFRESH_MS = 3000;

interface Slide {
  slideNumber: number;
  imageUrl: string;
}

/**
 * The teacher's live view: live-mode controls, the density overlay for one
 * slide and a per-slide bar chart. Refreshes every 3 s while the tab is visible.
 */
export function LiveHeatmap({ lectureId, slides }: { lectureId: string; slides: Slide[] }) {
  const [selected, setSelected] = useState(1);
  const [grid, setGrid] = useState<number>(DEFAULT_GRID);
  const [data, setData] = useState<LectureHeatmap | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const live = data?.currentSlide ?? null;
  // While live, the heatmap follows the slide being presented.
  const shownNumber = live ?? selected;
  const shown = slides.find((s) => s.slideNumber === shownNumber) ?? slides[0];

  const load = useCallback(async () => {
    const res = await fetch(`/api/teacher/lectures/${lectureId}/heatmap?slide=${shownNumber}&grid=${grid}`, {
      cache: "no-store",
    });
    if (!res.ok) throw new Error("Couldn't load the heatmap. Retrying…");
    setData((await res.json()) as LectureHeatmap);
    setError("");
  }, [lectureId, shownNumber, grid]);

  useEffect(() => {
    let cancelled = false;
    const tick = () => {
      if (document.hidden) return;
      load().catch((e: Error) => !cancelled && setError(e.message));
    };
    tick();
    const id = setInterval(tick, REFRESH_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [load]);

  async function goLive(slide: number | null) {
    setBusy(true);
    setError("");
    try {
      const res = await fetch(`/api/teacher/lectures/${lectureId}/live`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ slide }),
      });
      if (!res.ok) throw new Error("Couldn't change the live slide. Try again.");
      if (slide === null && live !== null) setSelected(live);
      setData((d) => (d ? { ...d, currentSlide: slide } : d));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!shown) return null;
  const maxStudents = Math.max(1, ...(data?.slides.map((s) => s.students) ?? [0]));
  const heat = data?.slide?.slideNumber === shown.slideNumber ? data.slide : null;
  const summary = data?.slides.find((s) => s.slideNumber === shown.slideNumber);

  return (
    <Card className="mb-10 p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-ink">
            {live !== null ? (
              <span className="mr-2 inline-flex items-center gap-1.5 rounded-full bg-heat-hot/10 px-2.5 py-0.5 text-xs font-semibold uppercase tracking-wider text-heat-hot">
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-heat-hot" /> Live
              </span>
            ) : null}
            Slide {shown.slideNumber} of {slides.length}
          </h2>
          <p className="mt-0.5 text-xs text-ink-muted">
            {data ? `${data.active} active now · ${data.joined} joined` : "Loading…"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {live === null ? (
            <button
              disabled={busy}
              onClick={() => void goLive(shown.slideNumber)}
              className="rounded-full bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent-dark disabled:opacity-50"
            >
              Start live on this slide
            </button>
          ) : (
            <>
              <button
                disabled={busy || live <= 1}
                onClick={() => void goLive(live - 1)}
                className="rounded-full border border-line px-4 py-2 text-sm text-ink disabled:opacity-40"
              >
                ← Previous
              </button>
              <button
                disabled={busy || live >= slides.length}
                onClick={() => void goLive(live + 1)}
                className="rounded-full bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent-dark disabled:opacity-40"
              >
                Next →
              </button>
              <button
                disabled={busy}
                onClick={() => void goLive(null)}
                className="rounded-full border border-line px-4 py-2 text-sm text-ink-muted hover:text-danger disabled:opacity-40"
              >
                Stop live
              </button>
            </>
          )}
        </div>
      </div>

      <div className="relative overflow-hidden rounded-lg border border-line">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={shown.imageUrl} alt={`Slide ${shown.slideNumber}`} className="block w-full" />
        {heat && (
          <div
            aria-hidden
            className="pointer-events-none absolute inset-0 grid"
            style={{
              gridTemplateColumns: `repeat(${heat.grid.size}, 1fr)`,
              gridTemplateRows: `repeat(${heat.grid.size}, 1fr)`,
            }}
          >
            {heat.grid.cells.map((count, i) => {
              const colour = heat.grid.max ? heatColor(count / heat.grid.max) : null;
              return (
                <div
                  key={i}
                  style={colour ? { backgroundColor: colour, opacity: 0.25 + 0.4 * (count / heat.grid.max) } : undefined}
                />
              );
            })}
          </div>
        )}
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-3 text-xs text-ink-muted">
        <p>
          {summary
            ? `${summary.students} ${summary.students === 1 ? "student" : "students"} confused here · ${summary.wholeSlide} marked the whole slide`
            : " "}
        </p>
        <label className="flex items-center gap-2">
          Grid
          <select
            value={grid}
            onChange={(e) => setGrid(Number(e.target.value))}
            className="rounded-md border border-line bg-surface px-2 py-1 text-ink"
          >
            {GRID_SIZES.map((g) => (
              <option key={g} value={g}>
                {g} × {g}
              </option>
            ))}
          </select>
        </label>
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {error}
        </p>
      )}

      <h3 className="mb-2 mt-6 text-xs font-medium uppercase tracking-[0.15em] text-ink-muted">
        Confused students per slide
      </h3>
      <div className="flex h-32 items-end gap-1 border-b border-line" role="list">
        {(data?.slides ?? slides.map((s) => ({ slideNumber: s.slideNumber, students: 0, marks: 0, wholeSlide: 0 }))).map(
          (s) => {
            const t = s.students / maxStudents;
            const active = s.slideNumber === shown.slideNumber;
            return (
              <button
                key={s.slideNumber}
                role="listitem"
                disabled={live !== null}
                onClick={() => setSelected(s.slideNumber)}
                title={`Slide ${s.slideNumber}: ${s.students} students, ${s.marks} marks, ${s.wholeSlide} whole-slide`}
                aria-label={`Slide ${s.slideNumber}: ${s.students} confused students`}
                className={`group flex h-full min-w-2 flex-1 flex-col justify-end rounded-t ${active ? "bg-accent/10" : ""}`}
              >
                <span
                  className="block w-full rounded-t"
                  style={{
                    height: `${Math.max(t * 100, s.students ? 4 : 1)}%`,
                    backgroundColor: heatColor(t) ?? "var(--color-line)",
                  }}
                />
              </button>
            );
          },
        )}
      </div>
      <div className="mt-1 flex gap-1 text-[10px] text-ink-faint">
        {(data?.slides ?? slides).map((s) => (
          <span key={s.slideNumber} className="min-w-2 flex-1 text-center">
            {slides.length <= 30 || s.slideNumber % 5 === 0 ? s.slideNumber : ""}
          </span>
        ))}
      </div>
    </Card>
  );
}
