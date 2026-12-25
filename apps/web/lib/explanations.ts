// Shapes returned by the AI service's explanation routes (services/ai/app/api.py
// and generation.py), passed through unchanged to the browser. Types only, so
// client components can import them (plus a few constants shared with lib/review.ts). Teacher-only: none of this reaches students (they get lib/study-types.ts).

export const CONTEXT_MODES = ["crop_only", "crop_full", "crop_full_neighbours"] as const;
export type ContextMode = (typeof CONTEXT_MODES)[number];

export const REJECT_REASONS = ["wrong", "off_region", "too_vague", "too_advanced", "other"] as const;
export type RejectReason = (typeof REJECT_REASONS)[number];

/** Same limit and word rule as the model's output (services/ai/app/explain_schema.py). */
export const MAX_EXPLANATION_WORDS = 120;
export const wordCount = (text: string) => text.match(/\S+/g)?.length ?? 0;

export type JobStatus = "queued" | "running" | "done" | "failed";

export interface ExplanationRequested {
  jobId: string;
  hotspotId: string;
  status: JobStatus;
  /** An earlier request with identical inputs was reused instead of calling the model again. */
  cached: boolean;
}

export interface QuizItemDraft {
  id: string;
  position: number;
  question: string;
  options: string[];
  answerIndex: number;
  rationale: string;
}

/** The teacher's own check question for an approved explanation (Phase 6). */
export interface TransferDraft {
  id: string;
  question: string;
  options: string[];
  answerIndex: number;
  rationale: string;
  /** Students who have answered it; once any have, it is locked. */
  answers: number;
}

export interface ExplanationDraft {
  id: string;
  status: "draft" | "approved" | "rejected" | "failed";
  regionSummary: string | null;
  likelyConfusion: string | null;
  text: string | null;
  confidence: "high" | "medium" | "low" | null;
  needsTeacherAttention: boolean;
  error: string | null;
  tokensIn: number;
  tokensOut: number;
  /** Decimal string, e.g. "0.000800". */
  costUsd: string;
  latencyMs: number;
  model: string;
  /** Distance of the current text from the model's (0 to 1), if a teacher edited it. */
  editDistance: number | null;
  /** The AI's two questions. */
  quiz: QuizItemDraft[];
  transfer: TransferDraft | null;
  /** Students who have opened it. */
  views: number;
}

export interface ExplanationItem {
  job: {
    id: string;
    status: JobStatus;
    error: string | null;
    attempts: number;
    createdAt: string;
    contextMode: ContextMode;
    model: string;
    promptVersion: string;
  };
  hotspot: {
    id: string;
    slideNumber: number;
    imageUrl: string;
    bbox: Box;
    /** The region the model was shown: bbox plus padding, clamped to the slide. */
    crop: Box;
    uniqueStudents: number;
    activeStudents: number;
    markCount: number;
  };
  /** Null until the job has run. */
  explanation: ExplanationDraft | null;
}

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface ReviewSummary {
  /** Distinct regions that had a draft requested. */
  hotspots: number;
  generated: number;
  approved: number;
  rejected: number;
  failed: number;
  /** approved / (approved + rejected); null before any review. */
  approvalRate: number | null;
  /** Mean over approved drafts of the distance from the model's text (0 = unedited). */
  meanEditDistance: number | null;
  edited: number;
  costUsd: string;
}

export interface LectureExplanations {
  model: string;
  spentUsd: string;
  capUsd: string;
  /** Whether a drain started now would find a job. Missing from an AI service deployed before this field. */
  claimable?: boolean;
  summary: ReviewSummary;
  items: ExplanationItem[];
}

/** Jobs still pending may have lost their function to a timeout, or be waiting out a backoff: restart them,
 * unless the AI service says no job can be claimed yet (one is running, or the backoff isn't over). */
export function needsDrain(data: LectureExplanations | null): boolean {
  const pending = data?.items?.some((i) => i.job.status === "queued" || i.job.status === "running") ?? false;
  return pending && data?.claimable !== false;
}

/** Fired on `window` after the teacher asks for explanations, so the drafts panel refreshes. */
export const EXPLANATIONS_REQUESTED = "explanations:requested";
