"use client";

import { useState } from "react";

interface Slide {
  id: string;
  slideNumber: number;
  imageUrl: string;
}

/** Phase 0: browse the slides. Phase 1 adds tapping to mark confusing regions. */
export function SlideViewer({ lectureName, slides }: { lectureName: string; slides: Slide[] }) {
  const [index, setIndex] = useState(0);
  const slide = slides[index];
  if (!slide) return <p className="text-center text-sm text-ink-muted">This lecture has no slides.</p>;

  return (
    <div className="flex flex-col items-center">
      <h1 className="text-center text-lg font-semibold text-ink">{lectureName}</h1>
      <p className="mb-4 mt-1 font-mono text-xs uppercase tracking-[0.2em] text-accent">
        Slide {slide.slideNumber} of {slides.length}
      </p>
      <div className="w-full overflow-hidden rounded-xl border border-line bg-surface">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={slide.imageUrl} alt={`Slide ${slide.slideNumber}`} className="w-full" />
      </div>
      <div className="mt-6 flex w-full items-center justify-between">
        <button
          onClick={() => setIndex((i) => i - 1)}
          disabled={index === 0}
          className="rounded-full px-5 py-3 text-sm font-medium text-ink-muted disabled:opacity-40"
        >
          Previous
        </button>
        <button
          onClick={() => setIndex((i) => i + 1)}
          disabled={index === slides.length - 1}
          className="rounded-full bg-accent px-6 py-3 text-sm font-medium text-white hover:bg-accent-dark disabled:opacity-40"
        >
          Next
        </button>
      </div>
    </div>
  );
}
