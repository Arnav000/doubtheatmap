"use client";

import { useCallback, useEffect, useState } from "react";
import { Card } from "@/components/ui";
import {
  EXPLANATIONS_REQUESTED,
  type ExplanationItem,
  type LectureExplanations,
} from "@/lib/explanations";

const POLL_MS = 3000;

function usd(value: string): string {
  const n = Number(value);
  return n < 0.01 && n > 0 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`;
}

const MODE_LABEL: Record<string, string> = {
  crop_only: "region only",
  crop_full: "region + slide",
  crop_full_neighbours: "region + slide + neighbours",
};

/**
 * AI-generated explanation drafts for this lecture. Teacher-only: drafts are
 * never shown to students (approving them comes in Phase 4). Polls while any
 * job is still queued or running, and refreshes when the heatmap asks for more.
 */
export function ExplanationDrafts({ lectureId }: { lectureId: string }) {
  const [data, setData] = useState<LectureExplanations | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    const res = await fetch(`/api/teacher/lectures/${lectureId}/explanations`, { cache: "no-store" });
    const body = (await res.json().catch(() => null)) as LectureExplanations | { error?: string } | null;
    if (!res.ok || !body || !("items" in body)) {
      setError((body as { error?: string } | null)?.error ?? "Couldn't load the drafts.");
      return;
    }
    setData(body);
    setError("");
  }, [lectureId]);

  const pending = data?.items.some((i) => i.job.status === "queued" || i.job.status === "running") ?? false;

  useEffect(() => {
    const refresh = () => void load().catch(() => setError("Couldn't load the drafts."));
    refresh();
    window.addEventListener(EXPLANATIONS_REQUESTED, refresh);
    return () => window.removeEventListener(EXPLANATIONS_REQUESTED, refresh);
  }, [load]);

  useEffect(() => {
    if (!pending) return;
    const id = setInterval(() => {
      if (!document.hidden) void load().catch(() => undefined);
    }, POLL_MS);
    return () => clearInterval(id);
  }, [pending, load]);

  return (
    <Card className="mb-10 p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-ink">Explanation drafts</h2>
          <p className="mt-0.5 text-xs text-ink-muted">
            Drafts are visible only to you. Students see nothing until you approve it (coming next).
          </p>
        </div>
        {data && (
          <p className="text-xs text-ink-muted" title={`Model: ${data.model}`}>
            AI spend {usd(data.spentUsd)} of {usd(data.capUsd)} for this lecture
          </p>
        )}
      </div>
      {error && (
        <p role="alert" className="mt-3 text-sm text-danger">
          {error}
        </p>
      )}
      {data && data.items.length === 0 && (
        <p className="mt-3 text-sm text-ink-faint">None yet. Use &ldquo;Explain this&rdquo; on a hotspot above.</p>
      )}
      {data && data.items.length > 0 && (
        <ul className="mt-4 space-y-4">
          {data.items.map((item) => (
            <DraftCard key={item.job.id} item={item} />
          ))}
        </ul>
      )}
    </Card>
  );
}

function DraftCard({ item }: { item: ExplanationItem }) {
  const { job, hotspot, explanation: e } = item;
  const heading = `Slide ${hotspot.slideNumber} · ${hotspot.uniqueStudents} of ${hotspot.activeStudents} students`;

  if (job.status === "queued" || job.status === "running") {
    return (
      <li className="rounded-lg border border-line px-4 py-3">
        <p className="text-sm font-medium text-ink">{heading}</p>
        <p role="status" className="mt-1 text-xs text-ink-muted">
          {job.status === "queued" ? "Waiting to generate…" : "Generating…"}
          {job.attempts > 1 && job.error ? ` Retrying after: ${job.error}` : ""}
        </p>
      </li>
    );
  }

  if (!e || e.status === "failed") {
    return (
      <li className="rounded-lg border border-danger/30 px-4 py-3">
        <p className="text-sm font-medium text-ink">{heading}</p>
        <p className="mt-1 text-xs text-danger">Couldn&rsquo;t generate: {e?.error ?? job.error ?? "unknown error"}</p>
        {e && <Meta item={item} />}
      </li>
    );
  }

  return (
    <li className="rounded-lg border border-line px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-medium text-ink">{heading}</p>
        <span className="flex flex-wrap gap-1.5 text-[11px] font-medium">
          <span className="rounded-full bg-ink/5 px-2 py-0.5 text-ink-muted">Draft · not visible to students</span>
          {e.needsTeacherAttention && (
            <span className="rounded-full bg-heat-hot/10 px-2 py-0.5 text-heat-hot">Needs your attention</span>
          )}
          <span className="rounded-full bg-ink/5 px-2 py-0.5 text-ink-muted">{e.confidence} confidence</span>
        </span>
      </div>
      <dl className="mt-2 space-y-1 text-xs text-ink-muted">
        <div>
          <dt className="inline font-medium text-ink">Region: </dt>
          <dd className="inline">{e.regionSummary}</dd>
        </div>
        <div>
          <dt className="inline font-medium text-ink">Likely confusion: </dt>
          <dd className="inline">{e.likelyConfusion}</dd>
        </div>
      </dl>
      <p className="mt-3 text-sm leading-relaxed text-ink">{e.text}</p>
      <ol className="mt-3 space-y-3">
        {e.quiz.map((q) => (
          <li key={q.position} className="text-sm">
            <p className="font-medium text-ink">
              Q{q.position + 1}. {q.question}
            </p>
            <ul className="mt-1 grid gap-1 sm:grid-cols-2">
              {q.options.map((option, i) => (
                <li
                  key={i}
                  className={`rounded-md border px-2 py-1 text-xs ${
                    i === q.answerIndex ? "border-accent bg-accent/5 text-ink" : "border-line text-ink-muted"
                  }`}
                >
                  {i === q.answerIndex && <span className="sr-only">Correct answer: </span>}
                  {option}
                </li>
              ))}
            </ul>
            <p className="mt-1 text-xs text-ink-faint">{q.rationale}</p>
          </li>
        ))}
      </ol>
      <Meta item={item} />
    </li>
  );
}

function Meta({ item }: { item: ExplanationItem }) {
  const e = item.explanation;
  if (!e) return null;
  return (
    <p className="mt-3 text-[11px] text-ink-faint">
      {e.model} · {MODE_LABEL[item.job.contextMode] ?? item.job.contextMode} · {item.job.promptVersion} ·{" "}
      {e.tokensIn.toLocaleString()} in / {e.tokensOut.toLocaleString()} out · {usd(e.costUsd)} ·{" "}
      {(e.latencyMs / 1000).toFixed(1)} s
    </p>
  );
}
