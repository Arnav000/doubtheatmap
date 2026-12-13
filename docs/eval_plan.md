# Evaluation plan (pre-registration)

> **Status: DRAFT, for Arnav to finalise before any run.** This file is committed before any evaluation run, so git history shows the hypotheses and analysis were fixed before the results. Once the first paid run starts, edits here go in a dated "Changes after data collection" section at the end, never in place.

## Question

How good are the explanation drafts for real confusion hotspots on lecture slides, and how much do (a) the context given to the model and (b) the choice of model matter?

## Eval set

- About 40 hotspots, frozen in `eval/data/hotspots.jsonl` by `python -m eval.export`. Every run records the set file's sha256, and the report refuses to mix runs made from different sets.
- **Sources:** organic hotspots from a recruited marking session (preferred), and curated ones (boxes drawn by hand on real slides). Each item records its source. The README states the mix, and curated items are listed as a limitation ("not organic").
- The set is fixed before the first run and not changed afterwards.

## Conditions (5)

| # | Context mode | Model |
|---|---|---|
| 1 | `crop_only` | default model |
| 2 | `crop_full` | default model |
| 3 | `crop_full_neighbours` | default model |
| 4 | `crop_full_neighbours` | second model |
| 5 | `crop_full_neighbours` | third model (open-weights) |

- **Default model:** `gemini-3.5-flash-lite` (to confirm). Second: `claude-opus-5-5` (to confirm). Third: an open-weights model (to choose; it needs a provider adapter first).
- **The model comparison uses `crop_full_neighbours`, fixed now, not the mode that wins the ablation.** This is the production default. Picking the mode from the results would mean labelling the model comparison as a second, recognisable batch, which weakens the blinding. If another mode wins the ablation, the report says so and doesn't re-run.
- Everything else is held constant: prompt `explain_v1`, its pinned generation settings, the validation rules, and one repair attempt. This is exactly the production pipeline. Claude's server-side refusal fallbacks are off, so every output comes from the model named.

## Outcomes

Labelled by Arnav, blind to condition: all 5 conditions in one shuffled batch, each with a random `item_id`, with the mapping kept in a file not opened until labelling is done. For every item the labeller sees the same context for that hotspot (the crop with the box outlined, the whole slide, the slide text), whatever the condition was given.

- **Primary:** `correct = yes` (the explanation is right about the region). `partial` counts as not correct.
- **Secondary:**
  - `correct ∈ {yes, partial}`;
  - `grounded = yes` (it explains what's inside the region);
  - `quiz_valid = yes` (answerable, exactly one correct option);
  - mean latency and mean cost per item;
  - the generation failure rate.
- **Failure categories**, for items not labelled `correct = yes`: misread diagram, off-region, generic, wrong math/formula, other.
- **Generation failures** (a refusal, output still invalid after repair, an error) count as `no` on every outcome, and the denominator stays n. They're labelled automatically and kept out of the labelling sheet, because their error text would reveal the provider.

## Hypotheses

Draft. Arnav to edit, then delete this line.

- **H1:** Adding the whole slide raises correctness: `crop_full` > `crop_only`. A crop alone loses the symbols and labels that give the region its meaning.
- **H2:** Adding the neighbouring slides' text raises correctness further, mainly on slides whose region continues an argument from the previous slide: `crop_full_neighbours` ≥ `crop_full`.
- **H3:** `crop_only` has the most `generic` and `misread diagram` failures.
- **H4:** The models differ less than the context modes do, given the same prompt and validation.

## Analysis

- Every rate is reported as `k/n (p%)` with a 95% Wilson interval.
- **Comparisons:** exact McNemar tests on the primary outcome, paired by hotspot over items present in both conditions. Each comparison reports its own n.
  - **Ablation family (3 tests):** 1 vs 2, 2 vs 3, 1 vs 3.
  - **Model family (3 tests):** 3 vs 4, 3 vs 5, 4 vs 5.
  - p-values are shown raw and Holm-adjusted within each family. A difference is claimed only if its Holm-adjusted p < 0.05.
- **Sample size:** n ≈ 40, so one item is about 2.5 points. Differences whose intervals overlap heavily are described as "not distinguishable at this sample size", not as wins.
- **LLM judge:** same rubric, pinned version, from a different model family than the generator being judged where possible. Agreement with Arnav's labels is given as Cohen's κ, with percent agreement alongside, for `correct` (3 classes), `grounded` and `quiz_valid`.
  - `failure_category` agreement is computed only over items that both raters marked as not correct.
  - Human labels are the primary metric. Judge scores are secondary, especially in the model comparison, where the judge shares a family with one of the compared models.
- **Error breakdown:** failure-category counts per condition.

## What would change the product

- If `crop_only` is as correct as the modes with more context, the default mode becomes `crop_only`, which is cheaper.
- If a cheaper model is not distinguishable from a dearer one on the primary outcome, the cheaper one stays the default.

## Known limits, decided in advance

- **One labeller** (Arnav), who also built the system. Blinding reduces the bias but doesn't remove it.
- **Some things can't be blinded:** model writing style, and explanations that mention the next slide (which shows the context mode).
- **Curated hotspots aren't organic confusion.**
- **The set is small (n ≈ 40)** and comes from a few lecture decks, so results may not generalise to other subjects.
