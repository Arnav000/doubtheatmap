import { describe, expect, it } from "vitest";
import { levenshtein, normalisedEditDistance } from "@/lib/edit-distance";
import { ReviewInput, quizText } from "@/lib/review";

describe("edit distance", () => {
  it("counts insertions, deletions and substitutions", () => {
    expect(levenshtein("kitten", "sitting")).toBe(3);
    expect(levenshtein("", "abc")).toBe(3);
    expect(levenshtein("abc", "")).toBe(3);
    expect(levenshtein("same", "same")).toBe(0);
  });

  it("normalises by the longer string", () => {
    expect(normalisedEditDistance("", "")).toBe(0);
    expect(normalisedEditDistance("abc", "abc")).toBe(0);
    expect(normalisedEditDistance("abc", "")).toBe(1);
    expect(normalisedEditDistance("kitten", "sitting")).toBeCloseTo(3 / 7);
  });
});

const quizItem = (id: string, options = ["A", "B", "C", "D"]) => ({
  id,
  question: "Q?",
  options,
  answerIndex: 0,
  rationale: "Because.",
});
const ID1 = "11111111-1111-4111-8111-111111111111";
const ID2 = "22222222-2222-4222-8222-222222222222";

describe("review input", () => {
  const edit = (text: string, quiz = [quizItem(ID1), quizItem(ID2)]) =>
    ReviewInput.safeParse({ action: "edit_approve", text, quiz });

  it("applies the model's word limit to teacher edits", () => {
    const words = (n: number) => Array.from({ length: n }, () => "w").join(" ");
    expect(edit(words(120)).success).toBe(true);
    const tooLong = edit(words(121));
    expect(tooLong.success).toBe(false);
    expect(tooLong.error?.issues[0].message).toMatch(/at most 120 words/);
    expect(edit("   ").success).toBe(false);
  });

  it("needs 2 questions with 4 different options", () => {
    expect(edit("ok", [quizItem(ID1)]).success).toBe(false);
    const dup = edit("ok", [quizItem(ID1, ["Yes", " yes ", "No", "Maybe"]), quizItem(ID2)]);
    expect(dup.error?.issues[0].message).toMatch(/all be different/);
    expect(edit("ok", [quizItem(ID1, ["A", "B", "C"]), quizItem(ID2)]).success).toBe(false);
  });

  it("only accepts the listed reject reasons", () => {
    expect(ReviewInput.safeParse({ action: "reject", reason: "too_vague" }).success).toBe(true);
    expect(ReviewInput.safeParse({ action: "reject", reason: "meh" }).success).toBe(false);
    expect(ReviewInput.safeParse({ action: "reject" }).success).toBe(false);
  });

  it("serialises a quiz item with its answer marked", () => {
    expect(quizText({ question: "Q", options: ["a", "b", "c", "d"], answerIndex: 2, rationale: "R" })).toBe(
      "Q\n- a\n- b\n* c\n- d\nR",
    );
  });
});
