"use client";

import { useEffect, useRef, useState, type MouseEvent } from "react";
import type { Mark } from "@/lib/marks";
import { MAX_REGION_MARKS } from "@/lib/mark-rules";
import { LIVE_POLL_MS } from "@/lib/live";
import { STUDY_NOTICE, type PublishedRegion } from "@/lib/study-types";
import { ExplanationPanel } from "@/components/ExplanationPanel";

interface Slide {
  id: string;
  slideNumber: number;
  imageUrl: string;
}

/** A mark as the student sees it. Only `saved` marks are confirmed by the server. */
type ViewMark = Mark & { state: "saved" | "saving" | "removing" };

async function errorMessage(res: Response): Promise<string> {
  const data = (await res.json().catch(() => ({}))) as { error?: string };
  return data.error ?? "Couldn't save that. Check your connection and try again.";
}

/** Polls the teacher's current slide every 2 s, sending the last ETag so an
 * unchanged answer is a bodiless 304. Skips polls while the tab is hidden. */
function useLiveSlide(code: string, initial: number | null, onChange: (slide: number | null) => void) {
  const [live, setLive] = useState(initial);
  const etag = useRef<string | null>(null);
  const onChangeRef = useRef(onChange);
  useEffect(() => {
    onChangeRef.current = onChange;
  });

  useEffect(() => {
    let cancelled = false;
    const poll = async () => {
      if (document.hidden) return;
      try {
        const res = await fetch(`/api/l/${code}/live`, {
          cache: "no-store",
          headers: etag.current ? { "If-None-Match": etag.current } : {},
        });
        if (cancelled || res.status !== 200) return;
        etag.current = res.headers.get("ETag");
        const { currentSlide } = (await res.json()) as { currentSlide: number | null };
        setLive(currentSlide);
        onChangeRef.current(currentSlide);
      } catch {
        // Offline for a moment; the next poll retries.
      }
    };
    const id = setInterval(poll, LIVE_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [code]);

  return live;
}

const REGIONS_POLL_MS = 30_000;

/** The lecture's published explanations (where only), refreshed while the tab is visible. */
function usePublishedRegions(code: string, initial: PublishedRegion[], enabled: boolean) {
  const [regions, setRegions] = useState(initial);
  useEffect(() => {
    if (!enabled) return;
    const refresh = async () => {
      if (document.hidden) return;
      try {
        const res = await fetch(`/api/l/${code}/explanations`, { cache: "no-store" });
        if (res.ok) setRegions(((await res.json()) as { regions: PublishedRegion[] }).regions);
      } catch {
        // Offline for a moment; the next refresh retries.
      }
    };
    const id = setInterval(refresh, REGIONS_POLL_MS);
    return () => clearInterval(id);
  }, [code, enabled]);
  return regions;
}

export function SlideViewer({
  code,
  lectureName,
  slides,
  initialMarks,
  initialLiveSlide,
  initialRegions = [],
  explainEnabled = false,
  studyNotice = false,
}: {
  code: string;
  lectureName: string;
  slides: Slide[];
  initialMarks: Mark[];
  initialLiveSlide: number | null;
  initialRegions?: PublishedRegion[];
  explainEnabled?: boolean;
  studyNotice?: boolean;
}) {
  const indexOf = (slideNumber: number | null) =>
    Math.max(0, slides.findIndex((s) => s.slideNumber === slideNumber));
  const [index, setIndex] = useState(() => (initialLiveSlide === null ? 0 : indexOf(initialLiveSlide)));
  const [marks, setMarks] = useState<ViewMark[]>(() => initialMarks.map((m) => ({ ...m, state: "saved" })));
  const [error, setError] = useState("");
  const tempId = useRef(0);
  const regions = usePublishedRegions(code, initialRegions, explainEnabled);
  const [openRegion, setOpenRegion] = useState<string | null>(null);

  // While live, students follow the teacher. When live mode stops they stay
  // on the last slide shown and can browse freely again.
  const live = useLiveSlide(code, initialLiveSlide, (slide) => {
    if (slide !== null) setIndex(indexOf(slide));
  });
  const following = live !== null;
  const shown = following ? indexOf(live) : index;

  const image = useRef<HTMLImageElement>(null);
  const nextUrl = slides[shown + 1]?.imageUrl;
  // Fetch the next slide's image early, so moving on shows it at once. Only after
  // the current one has loaded: on a slow connection they'd share the bandwidth.
  useEffect(() => {
    const img = image.current;
    if (!img || !nextUrl) return;
    const preload = () => {
      new Image().src = nextUrl;
    };
    if (img.complete) return preload();
    img.addEventListener("load", preload, { once: true });
    return () => img.removeEventListener("load", preload);
  }, [nextUrl]);

  const slide = slides[shown];
  if (!slide) return <p className="text-center text-sm text-ink-muted">This lecture has no slides.</p>;

  const onSlide = marks.filter((m) => m.slideId === slide.id);
  const regionMarks = onSlide.filter((m) => !m.wholeSlide);
  const wholeMark = onSlide.find((m) => m.wholeSlide);
  const slideRegions = regions.filter((r) => r.slideNumber === slide.slideNumber);
  const panelRegion = slideRegions.find((r) => r.id === openRegion) ?? null;

  async function save(body: object) {
    const id = `pending-${tempId.current++}`;
    const optimistic: ViewMark = {
      id,
      slideId: slide.id,
      x: "x" in body ? (body.x as number) : null,
      y: "y" in body ? (body.y as number) : null,
      wholeSlide: "wholeSlide" in body,
      state: "saving",
    };
    setError("");
    setMarks((all) => [...all, optimistic]);
    try {
      const res = await fetch(`/api/l/${code}/marks`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ slideId: slide.id, ...body }),
      });
      if (!res.ok) throw new Error(await errorMessage(res));
      const { mark } = (await res.json()) as { mark: Mark };
      setMarks((all) => all.map((m) => (m.id === id ? { ...mark, state: "saved" } : m)));
    } catch (e) {
      // Never leave a mark on screen that the server didn't store.
      setMarks((all) => all.filter((m) => m.id !== id));
      setError(e instanceof Error ? e.message : "Couldn't save that. Try again.");
    }
  }

  async function remove(mark: ViewMark) {
    if (mark.state !== "saved") return;
    setError("");
    setMarks((all) => all.map((m) => (m.id === mark.id ? { ...m, state: "removing" } : m)));
    try {
      const res = await fetch(`/api/l/${code}/marks/${mark.id}`, { method: "DELETE" });
      if (!res.ok && res.status !== 404) throw new Error(await errorMessage(res));
      setMarks((all) => all.filter((m) => m.id !== mark.id));
    } catch (e) {
      setMarks((all) => all.map((m) => (m.id === mark.id ? { ...m, state: "saved" } : m)));
      setError(e instanceof Error ? e.message : "Couldn't remove that. Try again.");
    }
  }

  function onTap(event: MouseEvent<HTMLImageElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    const clamp = (v: number) => Math.min(Math.max(v, 0), 1);
    if (regionMarks.length >= MAX_REGION_MARKS) {
      setError(`You can mark up to ${MAX_REGION_MARKS} spots on a slide. Tap one of your dots to remove it.`);
      return;
    }
    void save({
      x: clamp((event.clientX - rect.left) / rect.width),
      y: clamp((event.clientY - rect.top) / rect.height),
    });
  }

  return (
    <div className="flex flex-col items-center">
      <h1 className="text-center text-lg font-semibold text-ink">{lectureName}</h1>
      <p className="mb-1 mt-1 font-mono text-xs uppercase tracking-[0.2em] text-accent">
        Slide {slide.slideNumber} of {slides.length}
      </p>
      <p className="mb-4 text-center text-sm text-ink-muted">
        {following ? "Following your teacher. " : ""}Tap where you&apos;re confused. Tap a dot to remove it.
        {slideRegions.length > 0 && " Tap ? for help with a highlighted part."}
      </p>
      {studyNotice && (
        <p className="mb-4 w-full rounded-lg border border-line bg-ink/5 px-3 py-2 text-xs text-ink-muted">
          {STUDY_NOTICE}
        </p>
      )}

      <div className="w-full overflow-hidden rounded-xl border border-line bg-surface">
        <div className="relative">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            ref={image}
            src={slide.imageUrl}
            alt={`Slide ${slide.slideNumber}`}
            onClick={onTap}
            draggable={false}
            className="block w-full cursor-crosshair select-none"
          />
          {slideRegions.map((r) => (
            // The same marker in every arm: which arm a student is in only shows once it is open.
            <div
              key={r.id}
              className="pointer-events-none absolute rounded-md border-2 border-dashed border-accent/70"
              style={{
                left: `${r.bbox.x * 100}%`,
                top: `${r.bbox.y * 100}%`,
                width: `${r.bbox.w * 100}%`,
                height: `${r.bbox.h * 100}%`,
              }}
            >
              <button
                type="button"
                onClick={() => setOpenRegion(r.id)}
                aria-label="Help with this part of the slide"
                aria-expanded={openRegion === r.id}
                className="pointer-events-auto absolute -right-3 -top-3 flex h-7 w-7 items-center justify-center rounded-full bg-accent text-sm font-bold text-white shadow-md"
              >
                ?
              </button>
            </div>
          ))}
          {regionMarks.map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => void remove(m)}
              aria-label={m.state === "saved" ? "Remove this mark" : "Saving mark"}
              title={m.state === "saving" ? "Saving…" : "Remove this mark"}
              style={{ left: `${(m.x ?? 0) * 100}%`, top: `${(m.y ?? 0) * 100}%` }}
              className="absolute flex h-9 w-9 -translate-x-1/2 -translate-y-1/2 items-center justify-center"
            >
              <span
                className={
                  m.state === "saved"
                    ? "h-5 w-5 rounded-full border-2 border-white bg-heat-hot shadow-md"
                    : "h-5 w-5 animate-pulse rounded-full border-2 border-dashed border-heat-hot bg-white/70"
                }
              />
            </button>
          ))}
        </div>
      </div>

      <div className="mt-3 flex w-full flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          aria-pressed={wholeMark?.state === "saved"}
          disabled={wholeMark !== undefined && wholeMark.state !== "saved"}
          onClick={() => (wholeMark ? void remove(wholeMark) : void save({ wholeSlide: true }))}
          className={
            wholeMark
              ? "rounded-full border border-heat-hot bg-heat-hot/10 px-4 py-2 text-sm font-medium text-heat-hot disabled:opacity-60"
              : "rounded-full border border-line px-4 py-2 text-sm font-medium text-ink-muted hover:border-heat-hot hover:text-heat-hot"
          }
        >
          {wholeMark?.state === "saving"
            ? "Saving…"
            : wholeMark
              ? "Whole slide marked as confusing ✓"
              : "This whole slide is confusing"}
        </button>
        <p className="text-xs text-ink-faint">
          {regionMarks.filter((m) => m.state === "saved").length} of {MAX_REGION_MARKS} spots marked
        </p>
      </div>

      {panelRegion && (
        <ExplanationPanel key={panelRegion.id} code={code} id={panelRegion.id} onClose={() => setOpenRegion(null)} />
      )}

      <p role="alert" className="mt-3 min-h-5 text-center text-sm text-danger">
        {error}
      </p>

      {!following && (
        <div className="mt-3 flex w-full items-center justify-between">
          <button
            onClick={() => setIndex(shown - 1)}
            disabled={shown === 0}
            className="rounded-full px-5 py-3 text-sm font-medium text-ink-muted disabled:opacity-40"
          >
            Previous
          </button>
          <button
            onClick={() => setIndex(shown + 1)}
            disabled={shown === slides.length - 1}
            className="rounded-full bg-accent px-6 py-3 text-sm font-medium text-white hover:bg-accent-dark disabled:opacity-40"
          >
            Next
          </button>
        </div>
      )}
    </div>
  );
}
