// Shapes the student explanation routes return. Types only, so client
// components can import them.
import type { Box } from "@/lib/explanations";

export type Arm = "treatment" | "control" | "open";

/** A published explanation as the slide viewer lists it: where, never what. */
export interface PublishedRegion {
  id: string;
  slideNumber: number;
  bbox: Box;
}

export interface StudentQuestion {
  id: string;
  /** The teacher's transfer question comes first; the AI's two follow it. */
  kind: "transfer" | "ai";
  /** Empty while locked (the AI questions wait for the transfer answer). */
  question: string;
  options: string[];
  locked: boolean;
  /** Only after this student has answered: the answer is never sent before. */
  result: {
    chosenIndex: number;
    correct: boolean;
    answerIndex: number;
    rationale: string;
  } | null;
}

export interface StudentPanel {
  id: string;
  arm: Arm;
  /** The explanation. Null in the control arm, which only gets the questions. */
  text: string | null;
  questions: StudentQuestion[];
  /** Whether this student may say if it helped (only those who saw it). */
  canVote: boolean;
  helpful: boolean | null;
  stillConfused: boolean;
}

/** Window event the study switch fires with the new value, so the drafts list can update its labels. */
export const STUDY_CHANGED = "study:changed";

export const STUDY_NOTICE =
  "This lecture is part of a small study of AI-written explanations. For each highlighted region you may see an explanation, or only a short quiz. Your answers are anonymous.";
