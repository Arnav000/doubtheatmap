"use client";

import { useEffect, useState } from "react";
import type { StudentPanel, StudentQuestion } from "@/lib/study-types";

type Action =
  | { action: "open" }
  | { action: "answer"; quizItemId: string; chosenIndex: number }
  | { action: "vote"; helpful: boolean }
  | { action: "still_confused" };

/**
 * A published explanation for one region of a slide. What it shows depends on
 * the student's arm, which only the server knows: the explanation and its
 * questions, or (control) only the questions. Answers arrive only after the
 * student has answered.
 */
export function ExplanationPanel({ code, id, onClose }: { code: string; id: string; onClose: () => void }) {
  const [panel, setPanel] = useState<StudentPanel | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function send(body: Action) {
    setBusy(true);
    setError("");
    try {
      const res = await fetch(`/api/l/${code}/explanations/${id}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = (await res.json().catch(() => ({}))) as { panel?: StudentPanel; error?: string };
      if (!res.ok || !data.panel) throw new Error(data.error ?? "Something went wrong. Try again.");
      setPanel(data.panel);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't reach the server. Try again.");
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    // Opening logs the view; the server decides what this student sees.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void send({ action: "open" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  return (
    <section
      aria-label="Help with this part of the slide"
      className="mt-4 w-full rounded-xl border border-accent/40 bg-surface p-4 shadow-sm"
    >
      <div className="flex items-start justify-between gap-3">
        <h2 className="text-sm font-semibold text-ink">
          {panel?.text ? "About this part of the slide" : "Check your understanding"}
        </h2>
        <button onClick={onClose} className="text-xs text-ink-muted hover:text-ink">
          Close
        </button>
      </div>

      {!panel && !error && <p className="mt-2 text-sm text-ink-muted">Loading…</p>}

      {panel?.text && (
        <>
          <p className="mt-2 text-sm leading-relaxed text-ink">{panel.text}</p>
          <p className="mt-1 text-[11px] text-ink-faint">Written with AI and checked by your teacher.</p>
        </>
      )}

      {panel && (
        <ol className="mt-4 space-y-4">
          {panel.questions.map((q, i) => (
            <Question
              key={q.id}
              number={i + 1}
              q={q}
              busy={busy}
              onAnswer={(chosenIndex) => void send({ action: "answer", quizItemId: q.id, chosenIndex })}
            />
          ))}
        </ol>
      )}

      {panel && (
        <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-3 text-xs">
          {panel.canVote && (
            <>
              <span className="text-ink-muted">Did this help?</span>
              {[true, false].map((helpful) => (
                <button
                  key={String(helpful)}
                  disabled={busy}
                  aria-pressed={panel.helpful === helpful}
                  onClick={() => void send({ action: "vote", helpful })}
                  className={`rounded-full border px-3 py-1 disabled:opacity-50 ${
                    panel.helpful === helpful ? "border-accent bg-accent/10 text-accent" : "border-line text-ink-muted"
                  }`}
                >
                  {helpful ? "Yes" : "No"}
                </button>
              ))}
            </>
          )}
          <button
            disabled={busy || panel.stillConfused}
            onClick={() => void send({ action: "still_confused" })}
            className="ml-auto rounded-full border border-line px-3 py-1 text-ink-muted hover:text-heat-hot disabled:opacity-60"
          >
            {panel.stillConfused ? "Noted: still confused" : "I'm still confused"}
          </button>
        </div>
      )}

      <p role="alert" className="mt-2 min-h-4 text-xs text-danger">
        {error}
      </p>
    </section>
  );
}

function Question({
  number,
  q,
  busy,
  onAnswer,
}: {
  number: number;
  q: StudentQuestion;
  busy: boolean;
  onAnswer: (chosenIndex: number) => void;
}) {
  if (q.locked) {
    return (
      <li className="text-xs text-ink-faint">
        Q{number}. Answer the question above to see this one.
      </li>
    );
  }
  const r = q.result;
  return (
    <li className="text-sm">
      <p className="font-medium text-ink">
        Q{number}. {q.question}
      </p>
      <div className="mt-2 grid gap-1.5 sm:grid-cols-2">
        {q.options.map((option, i) => {
          const tone = !r
            ? "border-line text-ink hover:border-accent"
            : i === r.answerIndex
              ? "border-accent bg-accent/10 text-ink"
              : i === r.chosenIndex
                ? "border-danger bg-danger/10 text-ink"
                : "border-line text-ink-faint";
          return (
            <button
              key={i}
              disabled={busy || r !== null}
              onClick={() => onAnswer(i)}
              className={`rounded-md border px-3 py-2 text-left text-sm disabled:cursor-default ${tone}`}
            >
              {option}
            </button>
          );
        })}
      </div>
      {r && (
        <p role="status" className="mt-2 text-xs">
          <span className={r.correct ? "font-medium text-accent" : "font-medium text-danger"}>
            {r.correct ? "Correct." : "Not quite."}
          </span>{" "}
          <span className="text-ink-muted">{r.rationale}</span>
        </p>
      )}
    </li>
  );
}
