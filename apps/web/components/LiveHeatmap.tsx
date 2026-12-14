"use client";

import { useCallback, useEffect, useState } from "react";
import { DEFAULT_GRID, GRID_SIZES, heatColor } from "@/lib/heatmap";
import type { LectureHeatmap } from "@/lib/heatmap-data";
import { EXPLANATIONS_REQUESTED, type ExplanationRequested } from "@/lib/explanations";
import type { LectureHotspots } from "@/lib/hotspots";
import { Card } from "@/components/ui";

const REFRESH_MS = 3000;

interface Slide {
  slideNumber: number;
  imageUrl: string;
}

/**
 * The teacher's live view: live-mode controls, the density overlay and
 * hotspot boxes for one slide, and a per-slide bar chart. Refreshes every 3 s
 * while the tab is visible. Hotspots come from the AI service; if it's down,
 * the rest keeps working.
 */
export function LiveHeatmap({
  lectureId,
  slides,
  explainEnabled,
}: {
  lectureId: string;
  slides: Slide[];
  explainEnabled: boolean;
}) {
  const [selected, setSelected] = useState(1);
  const [grid, setGrid] = useState<number>(DEFAULT_GRID);
  const [data, setData] = useState<LectureHeatmap | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [hotspots, setHotspots] = useState<LectureHotspots | null>(null);
  const [hotspotNote, setHotspotNote] = useState("");
  const [saving, setSaving] = useState<string | null>(null);
  const [saved, setSaved] = useState<{ text: string; ok: boolean; on: string } | null>(null);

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

  const loadHotspots = useCallback(async () => {
    const res = await fetch(`/api/teacher/lectures/${lectureId}/hotspots?grid=${grid}`, { cache: "no-store" });
    if (!res.ok) {
      const body = (await res.json().catch(() => null)) as { error?: string } | null;
      setHotspots(null);
      setHotspotNote(`Hotspots unavailable: ${body?.error ?? "try again shortly."}`);
      return;
    }
    setHotspots((await res.json()) as LectureHotspots);
    setHotspotNote("");
  }, [lectureId, grid]);

  useEffect(() => {
    let cancelled = false;
    const tick = () => {
      if (document.hidden) return;
      load().catch((e: Error) => !cancelled && setError(e.message));
      loadHotspots().catch(() => !cancelled && setHotspotNote("Hotspots unavailable: try again shortly."));
    };
    tick();
    const id = setInterval(tick, REFRESH_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [load, loadHotspots]);

  // The "explanation requested" message only shows on the slide and grid it was made on.
  const view = `${shownNumber}/${grid}`;

  async function explain(key: string | null) {
    const on = view;
    setSaving(key ?? "all");
    setSaved(null);
    try {
      const res = await fetch(`/api/teacher/lectures/${lectureId}/explanations`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ slideNumber: shownNumber, grid, ...(key ? { key } : {}) }),
      });
      const body = (await res.json().catch(() => null)) as ExplanationRequested[] | { error?: string } | null;
      if (!res.ok || !Array.isArray(body)) {
        setSaved({ text: (body as { error?: string } | null)?.error ?? "Couldn't ask for it. Try again.", ok: false, on });
        void loadHotspots();
        return;
      }
      window.dispatchEvent(new Event(EXPLANATIONS_REQUESTED));
      const reused = body.filter((r) => r.cached).length;
      const fresh = body.length - reused;
      const drafts = (n: number) => (n === 1 ? "1 draft" : `${n} drafts`);
      setSaved({
        ok: true,
        on,
        text:
          fresh === 0
            ? "Already asked for: see the drafts below."
            : `Asked for ${drafts(fresh)}${reused ? ` (${reused} already asked for)` : ""}. ` +
              "It takes a few seconds; drafts appear under Explanation drafts below, visible only to you.",
      });
    } finally {
      setSaving(null);
    }
  }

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
  const boxes =
    hotspots?.grid === grid ? (hotspots.slides.find((s) => s.slideNumber === shown.slideNumber)?.hotspots ?? []) : [];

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
        {boxes.map((h, i) => (
          <div
            key={h.key}
            aria-hidden
            className="pointer-events-none absolute rounded-sm border-2 border-heat-hot"
            style={{
              left: `${h.bbox.x * 100}%`,
              top: `${h.bbox.y * 100}%`,
              width: `${h.bbox.w * 100}%`,
              height: `${h.bbox.h * 100}%`,
            }}
          >
            <span className="absolute -left-0.5 -top-0.5 rounded-br-md bg-heat-hot px-1.5 text-[11px] font-semibold leading-4 text-white">
              {i + 1}
            </span>
          </div>
        ))}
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

      <div className="mt-3 rounded-lg border border-line px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-ink">
            Hotspots on this slide{hotspots && boxes.length ? ` (${boxes.length})` : ""}
          </h3>
          {explainEnabled && boxes.length > 1 && (
            <button
              disabled={saving !== null}
              onClick={() => void explain(null)}
              className="rounded-full border border-accent px-3 py-1 text-xs font-medium text-accent hover:bg-accent/10 disabled:opacity-50"
            >
              {saving === "all" ? "Asking…" : "Explain all hotspots on this slide"}
            </button>
          )}
        </div>
        {hotspotNote ? (
          <p className="mt-1 text-xs text-ink-muted">{hotspotNote}</p>
        ) : !hotspots ? (
          <p className="mt-1 text-xs text-ink-muted">Loading…</p>
        ) : (
          <>
            <p className="mt-1 text-xs text-ink-muted">
              A spot is a hotspot when at least {hotspots.threshold} students mark it (15% of{" "}
              {hotspots.activeStudents} {live !== null ? "here now" : "joined"}, and never fewer than 3).
            </p>
            {boxes.length === 0 ? (
              <p className="mt-2 text-sm text-ink-faint">None yet.</p>
            ) : (
              <ol className="mt-2 space-y-1.5">
                {boxes.map((h, i) => (
                  <li key={h.key} className="flex flex-wrap items-center justify-between gap-2 text-sm text-ink">
                    <span>
                      <span className="mr-2 inline-block w-5 rounded bg-heat-hot text-center text-xs font-semibold text-white">
                        {i + 1}
                      </span>
                      {h.uniqueStudents} students · {h.markCount} marks
                      {h.wholeSlideStudents > 0 && (
                        <span className="text-ink-muted"> · includes {h.wholeSlideStudents} who marked the whole slide</span>
                      )}
                    </span>
                    {explainEnabled && (
                      <button
                        disabled={saving !== null}
                        onClick={() => void explain(h.key)}
                        className="rounded-full bg-accent px-3 py-1 text-xs font-medium text-white hover:bg-accent-dark disabled:opacity-50"
                      >
                        {saving === h.key ? "Asking…" : "Explain this"}
                      </button>
                    )}
                  </li>
                ))}
              </ol>
            )}
          </>
        )}
        {saved?.on === view && (
          <p role="status" className={`mt-2 text-xs ${saved.ok ? "text-ink-muted" : "text-danger"}`}>
            {saved.text}
          </p>
        )}
      </div>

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
