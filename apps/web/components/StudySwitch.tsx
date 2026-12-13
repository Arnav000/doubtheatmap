"use client";

import { useState } from "react";
import { STUDY_CHANGED } from "@/lib/study-types";

/**
 * Runs the lecture as a study: each student sees each explanation, or only
 * its questions, decided per region by the server. Locked once a student has
 * opened an explanation, so arms can't change mid-study.
 */
export function StudySwitch({
  lectureId,
  initialHoldout,
  locked,
}: {
  lectureId: string;
  initialHoldout: boolean;
  locked: boolean;
}) {
  const [holdout, setHoldout] = useState(initialHoldout);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function toggle(next: boolean) {
    setBusy(true);
    setError("");
    try {
      const res = await fetch(`/api/teacher/lectures/${lectureId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ holdout: next }),
      });
      const data = (await res.json().catch(() => ({}))) as { holdout?: boolean; error?: string };
      if (!res.ok) throw new Error(data.error ?? "Couldn't change that. Try again.");
      setHoldout(Boolean(data.holdout));
      window.dispatchEvent(new CustomEvent<boolean>(STUDY_CHANGED, { detail: Boolean(data.holdout) }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't reach the server. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mb-6 rounded-lg border border-line px-4 py-3 text-sm">
      <label className="flex items-center gap-3">
        <input
          type="checkbox"
          checked={holdout}
          disabled={busy || locked}
          onChange={(ev) => void toggle(ev.target.checked)}
        />
        <span className="font-medium text-ink">Run this lecture as a study</span>
      </label>
      <p className="mt-1 text-xs text-ink-muted">
        Half the students, chosen at random for each region, get only the check questions, so you can measure whether
        the explanations help. Students see a notice, and an explanation reaches them only once it has your check
        question. See docs/pilot_protocol.md before turning this on.
        {locked ? " Locked: students have already opened explanations." : ""}
      </p>
      {error && (
        <p role="alert" className="mt-1 text-xs text-danger">
          {error}
        </p>
      )}
    </div>
  );
}
