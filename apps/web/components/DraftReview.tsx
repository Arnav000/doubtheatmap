"use client";

import { useState } from "react";
import {
  MAX_EXPLANATION_WORDS,
  REJECT_REASONS,
  wordCount,
  type Box,
  type ExplanationItem,
  type QuizItemDraft,
  type RejectReason,
  type TransferDraft,
} from "@/lib/explanations";

export function usd(value: string): string {
  const n = Number(value);
  return n < 0.01 && n > 0 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`;
}

const MODE_LABEL: Record<string, string> = {
  crop_only: "region only",
  crop_full: "region + slide",
  crop_full_neighbours: "region + slide + neighbours",
};

const REASON_LABEL: Record<RejectReason, string> = {
  wrong: "Wrong",
  off_region: "About the wrong part of the slide",
  too_vague: "Too vague",
  too_advanced: "Too advanced",
  other: "Other",
};

const STATUS_BADGE: Record<string, [string, string]> = {
  draft: ["Draft", "bg-ink/5 text-ink-muted"],
  approved: ["Approved", "bg-accent/10 text-accent"],
  rejected: ["Rejected", "bg-danger/10 text-danger"],
};

/** One generation attempt for a hotspot, with the review actions. */
export function DraftReview({
  item,
  study,
  onChanged,
  compact = false,
}: {
  item: ExplanationItem;
  study: boolean;
  onChanged: () => void;
  compact?: boolean;
}) {
  const { job, hotspot, explanation: e } = item;
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [mode, setMode] = useState<"view" | "edit" | "reject">("view");

  async function send(url: string, body?: unknown, method = "POST"): Promise<boolean> {
    setBusy(true);
    setMessage("");
    try {
      const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const data = (await res.json().catch(() => null)) as { error?: string; cached?: boolean } | null;
      if (!res.ok) {
        setMessage(data?.error ?? "Something went wrong. Try again.");
        return false;
      }
      if (data?.cached) setMessage("A new draft was already requested for this one.");
      onChanged();
      return true;
    } catch {
      setMessage("Couldn't reach the server. Try again.");
      return false;
    } finally {
      setBusy(false);
    }
  }

  const review = (body: unknown) => send(`/api/teacher/explanations/${e!.id}/review`, body);
  const regenerate = () => send(`/api/teacher/jobs/${job.id}/regenerate`);
  const saveTransfer = (body: Omit<TransferDraft, "id" | "answers">) =>
    send(`/api/teacher/explanations/${e!.id}/transfer`, body, "PUT");
  const heading = `Slide ${hotspot.slideNumber} · ${hotspot.uniqueStudents} of ${hotspot.activeStudents} students`;
  const finished = job.status === "done" || job.status === "failed";
  const reviewable = e && e.status !== "failed";

  return (
    <div className={`px-4 py-3 ${e?.needsTeacherAttention && reviewable ? "border-l-4 border-heat-hot" : ""}`}>
      <div className="flex flex-wrap items-start gap-4">
        {!compact && <Crop imageUrl={hotspot.imageUrl} crop={hotspot.crop} bbox={hotspot.bbox} />}
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm font-medium text-ink">{compact ? `Attempt from ${time(job.createdAt)}` : heading}</p>
            {reviewable && (
              <span className="flex flex-wrap gap-1.5 text-[11px] font-medium">
                <span className={`rounded-full px-2 py-0.5 ${STATUS_BADGE[e.status][1]}`}>
                  {STATUS_BADGE[e.status][0]} · {audience(e.status, study && !e.transfer, e.views)}
                </span>
                {e.editDistance !== null && (
                  <span className="rounded-full bg-ink/5 px-2 py-0.5 text-ink-muted">
                    Edited ({Math.round(e.editDistance * 100)}% changed)
                  </span>
                )}
                <span className="rounded-full bg-ink/5 px-2 py-0.5 text-ink-muted">{e.confidence} confidence</span>
              </span>
            )}
          </div>

          {!finished && (
            <p role="status" className="mt-1 text-xs text-ink-muted">
              {job.status === "queued" ? "Waiting to generate…" : "Generating…"}
              {job.attempts > 1 && job.error ? ` Retrying after: ${job.error}` : ""}
            </p>
          )}

          {finished && !reviewable && (
            <p className="mt-1 text-xs text-danger">
              Couldn&rsquo;t generate: {e?.error ?? job.error ?? "unknown error"}
            </p>
          )}

          {reviewable && e.needsTeacherAttention && (
            <p className="mt-2 rounded-md bg-heat-hot/10 px-2 py-1 text-xs font-medium text-heat-hot">
              The model flagged this for your attention: it may have misread the region. Check it carefully.
            </p>
          )}

          {reviewable && mode === "edit" ? (
            <EditForm
              text={e.text ?? ""}
              quiz={e.quiz}
              busy={busy}
              onCancel={() => setMode("view")}
              onSave={async (text, quiz) => {
                if (await review({ action: "edit_approve", text, quiz })) setMode("view");
              }}
            />
          ) : (
            reviewable && <DraftContent item={item} />
          )}

          {reviewable && e.status === "approved" && mode !== "edit" && (
            <TransferQuestion transfer={e.transfer} busy={busy} onSave={saveTransfer} />
          )}

          {finished && mode !== "edit" && (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              {reviewable && e.status !== "approved" && (
                <button
                  disabled={busy}
                  onClick={() => void review({ action: "approve" })}
                  className="rounded-full bg-accent px-3 py-1 text-xs font-medium text-white hover:bg-accent-dark disabled:opacity-50"
                >
                  Approve
                </button>
              )}
              {reviewable && (
                <button
                  disabled={busy}
                  onClick={() => setMode("edit")}
                  className="rounded-full border border-accent px-3 py-1 text-xs font-medium text-accent hover:bg-accent/10 disabled:opacity-50"
                >
                  {e.status === "approved" ? "Edit" : "Edit, then approve"}
                </button>
              )}
              {reviewable && e.status !== "rejected" && mode !== "reject" && (
                <button
                  disabled={busy}
                  onClick={() => setMode("reject")}
                  className="rounded-full border border-line px-3 py-1 text-xs text-ink-muted hover:text-danger disabled:opacity-50"
                >
                  Reject
                </button>
              )}
              <button
                disabled={busy}
                onClick={() => void regenerate()}
                className="rounded-full border border-line px-3 py-1 text-xs text-ink-muted hover:text-ink disabled:opacity-50"
              >
                {reviewable ? "Regenerate" : "Try again"}
              </button>
            </div>
          )}

          {mode === "reject" && (
            <RejectForm
              busy={busy}
              onCancel={() => setMode("view")}
              onReject={async (reason) => {
                if (await review({ action: "reject", reason })) setMode("view");
              }}
            />
          )}

          {message && (
            <p role="status" className="mt-2 text-xs text-danger">
              {message}
            </p>
          )}
          {e && <Meta item={item} />}
        </div>
      </div>
    </div>
  );
}

/** Who sees this attempt: students once it is approved, and in a study once it also has its check question. */
function audience(status: string, needsQuestion: boolean, views: number): string {
  if (status !== "approved") return "not shown to students";
  if (needsQuestion) return "add a check question to show it in the study";
  return `shown to students · opened by ${views}`;
}

const time = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

/** The region the model saw (bbox plus padding), with the hotspot outlined. */
function Crop({ imageUrl, crop, bbox }: { imageUrl: string; crop: Box; bbox: Box }) {
  const [ratio, setRatio] = useState(16 / 9); // slide width ÷ height, corrected once the image loads
  return (
    <div
      className="relative w-56 shrink-0 overflow-hidden rounded-md border border-line bg-ink/5"
      style={{ aspectRatio: `${crop.w * ratio} / ${crop.h}` }}
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={imageUrl}
        alt={`The marked region of slide, as the model saw it`}
        onLoad={(ev) => setRatio(ev.currentTarget.naturalWidth / ev.currentTarget.naturalHeight || 16 / 9)}
        className="absolute max-w-none"
        style={{
          width: `${100 / crop.w}%`,
          left: `${(-crop.x / crop.w) * 100}%`,
          top: `${(-crop.y / crop.h) * 100}%`,
        }}
      />
      <div
        aria-hidden
        className="absolute rounded-sm border-2 border-heat-hot"
        style={{
          left: `${((bbox.x - crop.x) / crop.w) * 100}%`,
          top: `${((bbox.y - crop.y) / crop.h) * 100}%`,
          width: `${(bbox.w / crop.w) * 100}%`,
          height: `${(bbox.h / crop.h) * 100}%`,
        }}
      />
    </div>
  );
}

function DraftContent({ item }: { item: ExplanationItem }) {
  const e = item.explanation!;
  return (
    <>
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
          <li key={q.id} className="text-sm">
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
    </>
  );
}

function EditForm({
  text: initialText,
  quiz: initialQuiz,
  busy,
  onCancel,
  onSave,
}: {
  text: string;
  quiz: QuizItemDraft[];
  busy: boolean;
  onCancel: () => void;
  onSave: (text: string, quiz: Omit<QuizItemDraft, "position">[]) => Promise<void>;
}) {
  const [text, setText] = useState(initialText);
  const [quiz, setQuiz] = useState(initialQuiz);
  const words = wordCount(text);
  const tooLong = words > MAX_EXPLANATION_WORDS;
  const update = (id: string, change: Partial<QuizItemDraft>) =>
    setQuiz((qs) => qs.map((q) => (q.id === id ? { ...q, ...change } : q)));

  return (
    <form
      className="mt-3 space-y-4"
      onSubmit={(ev) => {
        ev.preventDefault();
        void onSave(
          text,
          quiz.map(({ id, question, options, answerIndex, rationale }) => ({ id, question, options, answerIndex, rationale })),
        );
      }}
    >
      <label className="block text-xs font-medium text-ink">
        Explanation
        <textarea value={text} onChange={(ev) => setText(ev.target.value)} rows={5} className={`mt-1 ${INPUT}`} />
        <span className={`mt-0.5 block font-normal ${tooLong ? "text-danger" : "text-ink-faint"}`}>
          {words} / {MAX_EXPLANATION_WORDS} words
        </span>
      </label>
      {quiz.map((q) => (
        <QuestionFields
          key={q.id}
          legend={`Question ${q.position + 1}`}
          name={`answer-${q.id}`}
          value={q}
          onChange={(change) => update(q.id, change)}
        />
      ))}
      <p className="text-xs text-ink-faint">The radio button marks the correct option.</p>
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={busy || tooLong}
          className="rounded-full bg-accent px-3 py-1 text-xs font-medium text-white hover:bg-accent-dark disabled:opacity-50"
        >
          Save and approve
        </button>
        <button type="button" onClick={onCancel} className="rounded-full border border-line px-3 py-1 text-xs text-ink-muted">
          Cancel
        </button>
      </div>
    </form>
  );
}

const INPUT = "w-full rounded-md border border-line bg-surface px-2 py-1 text-sm text-ink";

type Question = Pick<QuizItemDraft, "question" | "options" | "answerIndex" | "rationale">;

/** One multiple-choice question's inputs; the radio button marks the correct option. */
function QuestionFields({
  legend,
  name,
  value: q,
  onChange,
}: {
  legend: string;
  name: string;
  value: Question;
  onChange: (change: Partial<Question>) => void;
}) {
  return (
    <fieldset className="space-y-1.5 rounded-md border border-line p-3">
      <legend className="px-1 text-xs font-medium text-ink">{legend}</legend>
      <input aria-label="Question" value={q.question} onChange={(ev) => onChange({ question: ev.target.value })} className={INPUT} />
      {q.options.map((option, i) => (
        <div key={i} className="flex items-center gap-2">
          <input
            type="radio"
            name={name}
            aria-label={`Option ${i + 1} is correct`}
            checked={q.answerIndex === i}
            onChange={() => onChange({ answerIndex: i })}
          />
          <input
            aria-label={`Option ${i + 1}`}
            value={option}
            onChange={(ev) => onChange({ options: q.options.map((o, j) => (j === i ? ev.target.value : o)) })}
            className={INPUT}
          />
        </div>
      ))}
      <input
        aria-label="Why the answer is right"
        value={q.rationale}
        onChange={(ev) => onChange({ rationale: ev.target.value })}
        className={INPUT}
      />
    </fieldset>
  );
}

const EMPTY_QUESTION: Question = { question: "", options: ["", "", "", ""], answerIndex: 0, rationale: "" };

/**
 * The teacher's own check question for an approved explanation (the pilot's
 * primary outcome). Required in a study, optional otherwise; it locks once a
 * student has answered it.
 */
function TransferQuestion({
  transfer,
  busy,
  onSave,
}: {
  transfer: TransferDraft | null;
  busy: boolean;
  onSave: (q: Question) => Promise<boolean>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Question>(transfer ?? EMPTY_QUESTION);
  const locked = (transfer?.answers ?? 0) > 0;

  if (editing) {
    return (
      <form
        className="mt-4 space-y-2"
        onSubmit={async (ev) => {
          ev.preventDefault();
          if (await onSave(draft)) setEditing(false);
        }}
      >
        <QuestionFields
          legend="Your check question"
          name="answer-transfer"
          value={draft}
          onChange={(change) => setDraft((d) => ({ ...d, ...change }))}
        />
        <p className="text-xs text-ink-faint">
          Ask about the same idea in a new way, not a copy of the AI&rsquo;s questions. Students answer it before the AI&rsquo;s.
        </p>
        <div className="flex gap-2">
          <button
            type="submit"
            disabled={busy}
            className="rounded-full bg-accent px-3 py-1 text-xs font-medium text-white hover:bg-accent-dark disabled:opacity-50"
          >
            Save question
          </button>
          <button
            type="button"
            onClick={() => setEditing(false)}
            className="rounded-full border border-line px-3 py-1 text-xs text-ink-muted"
          >
            Cancel
          </button>
        </div>
      </form>
    );
  }

  return (
    <div className="mt-4 rounded-md border border-dashed border-line p-3 text-sm">
      <p className="text-xs font-medium uppercase tracking-[0.1em] text-ink-muted">Your check question</p>
      {transfer ? (
        <>
          <p className="mt-1 font-medium text-ink">{transfer.question}</p>
          <p className="mt-0.5 text-xs text-ink-faint">
            Answer: {transfer.options[transfer.answerIndex]} · answered by {transfer.answers}
            {locked ? " · locked now that students have answered" : ""}
          </p>
        </>
      ) : (
        <p className="mt-1 text-xs text-ink-muted">
          Write one question of your own to show this to students. It measures whether the explanation helped.
        </p>
      )}
      {!locked && (
        <button
          disabled={busy}
          onClick={() => {
            setDraft(transfer ?? EMPTY_QUESTION);
            setEditing(true);
          }}
          className="mt-2 rounded-full border border-accent px-3 py-1 text-xs font-medium text-accent hover:bg-accent/10 disabled:opacity-50"
        >
          {transfer ? "Edit question" : "Add question"}
        </button>
      )}
    </div>
  );
}

function RejectForm({
  busy,
  onCancel,
  onReject,
}: {
  busy: boolean;
  onCancel: () => void;
  onReject: (reason: RejectReason) => Promise<void>;
}) {
  const [reason, setReason] = useState<RejectReason>("wrong");
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
      <label className="flex items-center gap-2 text-ink">
        Why?
        <select
          value={reason}
          onChange={(ev) => setReason(ev.target.value as RejectReason)}
          className="rounded-md border border-line bg-surface px-2 py-1 text-ink"
        >
          {REJECT_REASONS.map((r) => (
            <option key={r} value={r}>
              {REASON_LABEL[r]}
            </option>
          ))}
        </select>
      </label>
      <button
        disabled={busy}
        onClick={() => void onReject(reason)}
        className="rounded-full bg-danger px-3 py-1 font-medium text-white disabled:opacity-50"
      >
        Reject
      </button>
      <button onClick={onCancel} className="rounded-full border border-line px-3 py-1 text-ink-muted">
        Cancel
      </button>
    </div>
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
