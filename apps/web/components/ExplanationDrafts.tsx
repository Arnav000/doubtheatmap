"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Card } from "@/components/ui";
import { DraftReview, usd } from "@/components/DraftReview";
import {
  EXPLANATIONS_REQUESTED,
  type ExplanationItem,
  type LectureExplanations,
  type ReviewSummary,
} from "@/lib/explanations";
import { STUDY_CHANGED } from "@/lib/study-types";

const POLL_MS = 3000;

/**
 * Teacher review of AI explanation drafts, one panel per hotspot. Students only
 * see what is approved, and in a study only once it has a check question
 * (lib/study.ts). Polls while a job is queued or running, and refreshes when
 * the heatmap asks for more drafts.
 */
export function ExplanationDrafts({ lectureId, initialStudy }: { lectureId: string; initialStudy: boolean }) {
  const [data, setData] = useState<LectureExplanations | null>(null);
  const [study, setStudy] = useState(initialStudy);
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

  const reload = useCallback(() => void load().catch(() => setError("Couldn't load the drafts.")), [load]);
  const pending = data?.items.some((i) => i.job.status === "queued" || i.job.status === "running") ?? false;

  useEffect(() => {
    const refresh = () => void load().catch(() => setError("Couldn't load the drafts."));
    refresh();
    window.addEventListener(EXPLANATIONS_REQUESTED, refresh);
    return () => window.removeEventListener(EXPLANATIONS_REQUESTED, refresh);
  }, [load]);

  useEffect(() => {
    const onStudy = (ev: Event) => setStudy((ev as CustomEvent<boolean>).detail);
    window.addEventListener(STUDY_CHANGED, onStudy);
    return () => window.removeEventListener(STUDY_CHANGED, onStudy);
  }, []);

  useEffect(() => {
    if (!pending) return;
    const id = setInterval(() => {
      if (!document.hidden) reload();
    }, POLL_MS);
    return () => clearInterval(id);
  }, [pending, reload]);

  // One panel per hotspot snapshot: the newest attempt first, earlier ones (regenerated) folded.
  const groups = useMemo(() => {
    const byHotspot = new Map<string, ExplanationItem[]>();
    for (const item of data?.items ?? []) {
      const list = byHotspot.get(item.hotspot.id) ?? [];
      list.push(item); // items arrive newest first
      byHotspot.set(item.hotspot.id, list);
    }
    return [...byHotspot.values()];
  }, [data]);

  return (
    <Card className="mb-10 p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-ink">Explanation drafts</h2>
          <p className="mt-0.5 text-xs text-ink-muted">
            Only you can see drafts. Students see an explanation once you approve it
            {study ? " and add your check question" : ""}.
          </p>
        </div>
        {data && (
          <p className="text-xs text-ink-muted" title={`Model: ${data.model}`}>
            AI spend {usd(data.spentUsd)} of {usd(data.capUsd)} for this lecture
          </p>
        )}
      </div>
      {data && data.items.length > 0 && <SummaryCard summary={data.summary} />}
      {error && (
        <p role="alert" className="mt-3 text-sm text-danger">
          {error}
        </p>
      )}
      {data && data.items.length === 0 && (
        <p className="mt-3 text-sm text-ink-faint">None yet. Use &ldquo;Explain this&rdquo; on a hotspot above.</p>
      )}
      <ul className="mt-4 space-y-4">
        {groups.map(([latest, ...earlier]) => (
          <li key={latest.hotspot.id} className="rounded-lg border border-line">
            <DraftReview item={latest} study={study} onChanged={reload} />
            {earlier.length > 0 && (
              <details className="border-t border-line px-4 py-2">
                <summary className="cursor-pointer text-xs text-ink-muted">
                  Earlier drafts for this hotspot ({earlier.length})
                </summary>
                <ul className="mt-2 space-y-3">
                  {earlier.map((item) => (
                    <li key={item.job.id} className="rounded-md border border-line">
                      <DraftReview item={item} study={study} onChanged={reload} compact />
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

function SummaryCard({ summary: s }: { summary: ReviewSummary }) {
  const pct = (n: number | null) => (n === null ? "–" : `${Math.round(n * 100)}%`);
  const stats: [string, string, string?][] = [
    ["Hotspots", String(s.hotspots)],
    ["Generated", String(s.generated), s.failed ? `${s.failed} failed` : undefined],
    ["Approved", String(s.approved)],
    ["Rejected", String(s.rejected)],
    ["Approval rate", pct(s.approvalRate), "approved ÷ reviewed"],
    [
      "Mean edit",
      s.meanEditDistance === null ? "–" : pct(s.meanEditDistance),
      `${s.edited} of ${s.approved} approved were edited`,
    ],
    ["AI cost", usd(s.costUsd)],
  ];
  return (
    <dl className="mt-4 flex flex-wrap gap-px overflow-hidden rounded-lg border border-line bg-line">
      {stats.map(([label, value, hint]) => (
        <div key={label} className="min-w-28 flex-1 bg-surface px-3 py-2" title={hint}>
          <dt className="text-[11px] uppercase tracking-wider text-ink-muted">{label}</dt>
          <dd className="mt-0.5 text-lg font-semibold tabular-nums text-ink">{value}</dd>
        </div>
      ))}
    </dl>
  );
}
