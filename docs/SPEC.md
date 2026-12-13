# DoubtHeatmap v2: task spec for Claude Code

**Target:** a portfolio project for AI engineer and applied AI roles.
**Author:** Arnav. This replaces `DOUBTHEATMAP_AI_SPEC.md` (v1).

## What this project must prove

A reviewer should come away believing these four things:

1. **I can ship a real product.** It is one coherent, secure, tested system that real students and teachers used.
2. **I can build a production AI pipeline.** A vision model works on real classroom data. Its output is structured and validated, prompts are versioned, results are cached, and cost and latency are tracked. A human approves everything before students see it.
3. **I can evaluate AI honestly.** An offline ablation over context modes and models uses blinded human labels, an LLM judge with measured agreement, and correct statistics for a small sample.
4. **I can measure real impact.** A classroom pilot uses a randomised holdout, so the claim "explanations helped" is causal, not anecdotal.

If a feature doesn't serve one of these four points, it is out of scope.

---

## Ground rules (read first, apply to every phase)

- **Phase by phase.** At the end of each phase, stop. Show the diff summary, list the commands to run and test, and wait for my go-ahead.
- **Explain non-obvious choices in 1–2 sentences** in a `docs/decisions.md` log (one entry per decision), so I can defend each choice in an interview.
- **Secrets:**
  - Never commit secrets. Read them from env vars, and commit `.env.example` files with placeholder values only.
  - CI runs `gitleaks`. A previous repo leaked a DB password in git history, so this rule is non-negotiable.
- **Anonymity.** Student data stays anonymous: no names or emails in any prompt, log or export. Students are identified only by opaque participant IDs.
- **Teacher control:**
  - AI generation is triggered by the teacher only. Nothing generates automatically.
  - Nothing AI-generated reaches students until a teacher approves it.
- **Feature flag.** All AI behaviour sits behind `AI_EXPLAIN_ENABLED`. With the flag off, the core heatmap product works on its own.
- **Ask before:**
  - adding heavy dependencies
  - changing the DB provider
  - changing the deployment setup
  - adding a new model provider
- **Don't overbuild.** No abstraction that a second caller doesn't need yet. No speculative config.
- **Tests come with the code.** Every phase ships its tests, and CI stays green.

## Reuse policy (the v1 code)

The v1 frontend repo (`ARIHANTJAIN2006/Classroom-Doubt-Heatmap-`) is a collaborator's repo with no license. **Before porting any of its code, I (Arnav) confirm that the collaborator has agreed**, and the README credits them.

Things worth porting:
- the Tailwind design tokens and heat-colour scale (`heatColor`)
- the login logic: timing-safe failure using a dummy bcrypt hash, and the httpOnly cookie
- the `app/llm.py` image-handling approach from my own backend repo: inline base64 images and Cloudinary downsizing

Rebuild everything else to the structure below. **Do not copy the v1 git history.**

---

## Architecture

```
doubtheatmap/                       (new repo under Arnav000)
  apps/web/          Next.js (App Router, TS): all UI, auth, upload, lecture CRUD,
                     student marking, heatmap. Talks to Postgres via Prisma.
  services/ai/       FastAPI (Python 3.12): text extraction, hotspots, generation
                     jobs, worker, provider adapters. Talks to Postgres via SQLAlchemy.
  services/ai/eval/  Python CLI: export, ablation runs, judge, stats, report
                     (inside the AI service so it runs the production pipeline, D-037).
  prisma/            schema.prisma + migrations — the ONLY schema source of truth.
  services/ai/prompts/  explain_v1.md, judge_v1.md, ... (versioned, immutable once used;
                     inside the service so they ship with it, D-030)
  docs/              decisions.md, architecture diagram, pilot protocol.
  .github/workflows/ ci.yml
```

### Service boundaries

- **The browser only talks to Next.js.** Next.js calls FastAPI server-to-server, with an `X-Internal-Secret` header, for AI routes only. FastAPI is never exposed to the browser and has no CORS.
- **Next.js routes check auth and lecture ownership**, then proxy to FastAPI.
- **FastAPI trusts only the internal secret.** It receives the `teacherId` from Next.js for logging.

### Schema

- **Prisma owns all migrations.**
- **SQLAlchemy models in `services/ai` mirror the schema.** CI enforces that they match: after `prisma migrate deploy` on a throwaway Postgres, a pytest compares SQLAlchemy `Base.metadata` with the live schema (tables, columns, types, nullability). The test fails on drift.

### Why two languages

The split exists because Python is the right home for Pydantic-validated LLM output, PyMuPDF, background jobs and the eval/stats stack. Vercel functions also have timeouts that suit request/response CRUD, not slow vision-model jobs. Log this in `decisions.md`.

### Deployment

| Piece | Where |
|---|---|
| Web app | Vercel |
| AI service | Vercel (a second project, Python functions; D-053 replaced Render) |
| Database | Neon Postgres |
| Images | Vercel Blob (D-053 replaced Cloudinary) |

### Data model (added phase by phase; names may be adjusted to match conventions, tell me if they are)

| Table | Phase | Key fields |
|---|---|---|
| `Participant` | 0 | id, lectureId, createdAt, lastSeenAt |
| `ConfusionMark` | 1 | id, slideId, participantId, x, y, wholeSlide, createdAt |
| `Hotspot` (snapshot) | 2 | id, slideId, bbox x/y/w/h, markCount, uniqueStudents, activeStudents, gridSize, source (organic/curated), createdAt |
| `GenerationJob` | 3 | id, hotspotId, contextMode, model, promptVersion, cacheKey, status, error, attempts, timestamps |
| `Explanation` | 3 | id, hotspotId, jobId, contextMode, model, promptVersion, status (draft/approved/rejected/failed), regionSummary, likelyConfusion, text, confidence, needsTeacherAttention, rawOutput, tokensIn, tokensOut, costUsd, latencyMs |
| `QuizItem` | 3 | id, explanationId, question, options (json), answerIndex, rationale, status, source (ai/teacher_transfer) |
| `ReviewAction` | 4 | id, explanationId or quizItemId, teacherId, action, rejectReason, beforeText, afterText, editDistance |
| `ExplanationView` | 6 | id, explanationId, participantId, viewedAt, helpful (up/down/null), stillConfused (bool/null) |
| `QuizAttempt` | 6 | id, quizItemId, participantId, arm (treatment/control), selectedIndex, correct, attemptedAt |

---

## Phase 0: Foundation (scaffold, port, security, CI)

- **Monorepo scaffold** as laid out above. Root README stub. `.env.example` for each app.
- **Prisma schema v1:**
  - Teacher, Lecture, Slide, ConfusionMark, Participant, LectureInsight
  - `createdAt` on every model
  - `Slide.text` (nullable)
  - `Lecture.currentSlide` (nullable)
  - **IDs are generated by the database:** `@id @default(dbgenerated("gen_random_uuid()")) @db.Uuid`. Prisma's `cuid()` is generated in the client, so rows inserted from SQLAlchemy would have no ID.
- **Auth:**
  - email + password using bcrypt and a `jose` JWT in an httpOnly cookie
  - middleware that protects **both** `/teacher/*` pages and `/api/teacher/*` routes
- **Participant identity:**
  - On join, the server creates a `Participant` row and sets a signed httpOnly cookie, scoped to that lecture, holding the opaque ID.
  - The client never chooses its own ID. This stops vote stuffing by clearing localStorage.
- **Rate limits** on login, signup, join and marking, using Upstash Ratelimit or a Postgres-backed equivalent. Ask me first if it adds a dependency.
  - Key the limits on the participant cookie, plus a per-lecture cap.
  - A whole class on campus Wi-Fi shares one IP address (NAT), so any per-IP limit must be generous: at least a few hundred joins per IP per lecture.
- **Upload:**
  - The browser uploads directly to Cloudinary with a signed upload (no PDF bytes pass through a Vercel function).
  - The signature restricts the upload parameters: `allowed_formats=pdf` and a fixed folder.
  - **Never trust what the client reports** about the file (`public_id`, size, page count).
  - After the upload, the server re-fetches the asset from the Cloudinary Admin API and checks the format, byte size and page count against the limits. If it fails any limit, the server deletes the asset and rejects the upload.
  - After the upload passes these checks, Next.js creates the Lecture and Slide rows and enqueues a text-extraction job in FastAPI.
- **Text extraction** in FastAPI: download `pdfUrl` once, extract per-page text with PyMuPDF, and write `Slide.text`. Log why this is server-side (deterministic, so ablation runs are reproducible) in `decisions.md`.
- **CI** (`ci.yml`):
  - lint and typecheck (web)
  - ruff and mypy (ai)
  - unit tests for both
  - the schema-drift test
  - `next build`
  - `gitleaks`

**Done when:** a teacher can sign up, upload a PDF and get a join code. Slides render, `Slide.text` is filled, CI is green, and no secrets are in history.

## Phase 1: Region marking and live mode

- **Students mark regions.** A student taps the slide where they're confused. Store the raw normalised point `(x, y ∈ [0,1])` in `ConfusionMark`, along with `participantId`, `slideId` and `createdAt`.
  - Store raw points, not grid cells, so the grid size is a query-time parameter and can be tuned later without a migration. Log this in `decisions.md`.
  - A student can remove their own mark. Cap the number of marks per student per slide (default 3).
  - Keep a one-tap "whole slide is confusing" option. Store it as a mark with a `wholeSlide=true` flag.
- **Restore and confirm.** On reload, the student's existing marks are restored from the server. A failed save shows an error; it never shows a fake "saved" state.
- **Live mode:**
  - The teacher presses "Start live". `Lecture.currentSlide` is set, and students follow the teacher's slide.
  - MVP transport: students poll a tiny endpoint every 2 s (ETag/304).
  - Log in `decisions.md` why this is polling and not SSE or websockets: Vercel streaming limits, and it is simpler. Note what would trigger an upgrade.
  - Outside live mode, students can browse freely, which serves the self-paced review use case.
- **QR code** on the lecture page, using `qrcode.react`.
- **Teacher heatmap:**
  - a per-slide density overlay, rendered from the marks into a grid at the current resolution, using the v1 heat-colour scale
  - a per-slide bar chart
  - live refresh

**Tests:** mark constraints, ownership checks, and that a participant can't read another lecture.

## Phase 2: Hotspot detection

- **Definition.** A hotspot is a connected cluster of grid cells (8-connectivity, configurable) where each cell's count of **unique students** is at least `max(MIN_STUDENTS=3, PCT=0.15 × active students)`.
  - *Active students* means `Participant` rows that joined this lecture. In live mode, count only those present during the session (seen polling in the last N minutes). Log why this is the denominator: using only students who marked something would inflate the percentages.
- **Output.** Merge each cluster into a bounding box with normalised coordinates. A whole-slide mark adds its weight to every cell.
- **API:** `GET /api/teacher/lectures/{id}/hotspots` (via Next → FastAPI). For each slide it returns a list of `{bbox, markCount, uniqueStudents}`.
- **Hotspots are computed live, not stored.** When the teacher clicks "Explain this", a **snapshot** `Hotspot` row is written, freezing the bbox and counts. Generated content attaches to the snapshot, so later marks can't change what was explained.
- **Teacher UI:**
  - hotspot boxes drawn on the heatmap, with counts
  - an "Explain this" button on each hotspot
  - "Explain all hotspots on this slide"
- **Unit tests:**
  - a single cell
  - diagonal-only adjacency (with 8-connectivity this merges; prove it)
  - the whole slide hot
  - a threshold exactly on the boundary
  - zero students
  - a whole-slide mark combined with point marks

## Phase 3: Generation pipeline

### Context bundle for a hotspot snapshot

| Field | Content |
|---|---|
| `crop` | The bbox region with 10% padding, cropped server-side from the downsized slide image |
| `full_slide` | The whole slide image, downsized |
| `slide_text` | `Slide.text` |
| `neighbours` | `text` of the previous and next slide |
| `lecture_meta` | Lecture name, topic |

- **Context modes** (for the ablation): `crop_only | crop_full | crop_full_neighbours`. The default is `crop_full_neighbours`.
- **Prompt hygiene.** Slide text goes inside clear delimiters and is treated as data. The system prompt says so.

### Provider adapters

- A minimal interface:
  ```
  generate(bundle, prompt_version) -> RawResult{text, tokens_in, tokens_out, latency_ms}
  ```
- Implementations:
  - **Gemini** (port the inline-base64 approach from v1 `llm.py`)
  - **Claude**
  - **one OpenAI-compatible endpoint** for an open-weights VLM, such as Qwen2.5-VL served through a hosted provider. **Ask me before adding this one.**
- The model is chosen by env var, as an exact pinned version string. Temperature is 0.2.
- Cost is `tokens × price`, using the price table in `services/ai/pricing.py`, with the date the prices were checked.

### Structured output, validated with Pydantic

```
{
  "region_summary": str,            // one sentence: what is inside the region
  "likely_confusion": str,          // the probable misconception or gap
  "explanation": str,               // ≤120 words, plain language, refers to slide content
  "quiz": [ {"question": str, "options": [str,str,str,str],
             "answer_index": 0-3, "rationale": str} ] (exactly 2),
  "confidence": "high"|"medium"|"low",
  "needs_teacher_attention": bool   // region unreadable or ambiguous
}
```

- **Validation also rejects** an explanation over 120 words, duplicate options, and an `answer_index` out of range.
- **The explanation must not give away the quiz answers.**
  - The prompt forbids stating them.
  - The judge rubric checks for "answer leakage", and leaked items are flagged in review.
  - Without this, a pilot treatment effect could just mean "the answer was in the text."
- **On a validation failure,** make one repair retry that includes the validation error. If that also fails, set `status=failed` and store the raw output and the error.

### Jobs

- A `GenerationJob` table plus a worker loop inside the FastAPI process. The worker claims jobs with `SELECT … FOR UPDATE SKIP LOCKED`.
- Status moves through `queued → running → done | failed`, and the UI polls it.
- Log why this design (it survives restarts and Render cold starts, and needs no Redis) over `BackgroundTasks` (lost on restart).

### Caching

- Key = `sha256(slide image bytes + bbox + context_mode + prompt_version + model)`.
- The same key never regenerates. "Regenerate" creates a new item with a new random `nonce` in the key and keeps the old item.

### Versioning and cost

- Every item stores `prompt_version`, `model`, `context_mode`, `tokens_in`, `tokens_out`, `cost_usd` and `latency_ms`.
- **Cost cap per lecture** (configurable, default $2). When the cap is reached, generation is refused with a clear message.
- **Teacher dashboard** shows total AI cost per lecture.

**Tests:**
- the validation path (valid, repairable, unrepairable)
- the cache hit
- the cost cap
- the job state machine
- the provider adapter, with a fake client (no real API calls in CI)

## Phase 4: Teacher review

- **Review panel per hotspot.** It shows the crop, the explanation, the likely confusion, the 2 quiz items and the confidence flag. It highlights `needs_teacher_attention`.
- **Actions:**
  - **Approve**
  - **Edit then approve.** Store the before and after text, plus a normalised Levenshtein edit distance.
  - **Reject**, with a reason: `wrong | off_region | too_vague | too_advanced | other`.
  - **Regenerate**
  - Each action writes a `ReviewAction` row.
- **Lecture summary card:** hotspots, generated, approved, rejected, approval rate, mean edit distance, AI cost.

## Phase 5: Offline evaluation (the headline result)

`eval/` is a CLI:

```
python -m eval.export   --lectures <ids> --out eval/hotspots.jsonl      # ~40 snapshots
python -m eval.run      --mode crop_only|crop_full|crop_full_neighbours --model <pinned> --set eval/hotspots.jsonl
python -m eval.label    --runs results/<run ids> --out eval/labels.csv   # blinded
python -m eval.judge    --runs ... --rubric prompts/judge_v1.md
python -m eval.report   --runs ... --labels eval/labels.csv
```

### Where the ~40 hotspots come from (before any pilot)

The MVP must not depend on the pilot, so the eval set has two possible sources:

- **(a) A recruited marking session.** 10–20 classmates mark real lecture decks through the app, which produces organic hotspots. This is preferred.
- **(b) Curated hotspots.** I draw hotspot boxes on real slides by hand.

`eval/export` records which source each item came from, and the README states the mix. Curated hotspots go in the limitations as "not organic".

### Experimental grid

- **Context-mode ablation:** 3 context modes × the default model.
- **Model comparison:** the best mode × 3 models (Gemini, Claude, open-weights).

### Blinded labelling

- `labels.csv` shuffles all items and gives each a random `item_id`.
- It hides the mode and model. The mapping is kept in a separate file that I don't open until labelling is done.

### Human labels per item

- `correct` (yes / partial / no)
- `grounded` (explains the content inside the region: yes / no)
- `quiz_valid` (answerable, exactly one correct option: yes / no)
- `failure_category`:
  - misread diagram
  - off-region
  - generic
  - wrong math/formula
  - other

### LLM judge

- Uses the same rubric, a different model family from the generator where possible, and a pinned version.
- **Report agreement with my labels as Cohen's κ** (with percent agreement shown alongside).
- **Human labels are the primary metric for the model comparison.** The judge shares a model family with one of the three compared models, so its scores are secondary there.

### Statistics (in `eval/stats.py`, unit-tested)

- Every rate is shown as `k/n (p%)` with a **95% Wilson interval**.
- **Mode and model comparisons use McNemar's test**, because every condition runs on the same hotspots (paired).
- The report states plainly that **n≈40, so one item ≈ 2.5 points**, and that differences inside the confidence intervals are not claimed.

### Report outputs

- **Markdown table columns:** condition | correct | grounded | quiz valid | avg latency | avg cost / item
- **Error breakdown** by failure category for each condition.
- **Results saved as JSON** in `results/`, with the git SHA, model, prompt version and timestamp.
- **Pre-registration.** Before running, write `docs/eval_plan.md` with the hypotheses (for example, "neighbour text improves correctness on diagram-heavy slides") and commit it. Applied AI teams value seeing hypotheses committed before the results.

## Phase 6: Student experience and pilot

### Student view

- Approved explanations appear as a small marker on the hotspot region. Tapping it opens the explanation and the 2-question quiz.
- Students can vote helpful or not helpful.
- After viewing, a student can choose "still confused", which is logged.

### Randomised holdout

- For each `(participantId, hotspotId)` pair, `hash(...) mod 2` decides whether that student sees the explanation (treatment) or not (control).
- **Both groups get the quiz.** Control students get it as "check your understanding" without the explanation.
- **This is deterministic,** so no assignment table is needed and the split is reproducible. Log this in `decisions.md`.
- **Primary outcome.** For each hotspot, the teacher writes one **transfer question**: a new question on the same concept, not drawn from the AI quiz. Accuracy on these questions is the primary outcome. AI-quiz accuracy is secondary.
- **Analysis:**
  - Each student answers on several hotspots, so attempts are not independent. Compute the treatment − control difference with a **cluster bootstrap by participant** (or a mixed-effects model) and a 95% CI.
  - 2–3 lectures is probably underpowered. Report the effect size and its interval whatever the result, including null results. Don't report only p-values.

### Logged data

All of this is anonymous:
- `ExplanationView`
- `QuizAttempt`
- `HelpfulVote`
- `StillConfused`
- the treatment/control arm

### Pilot protocol

`docs/pilot_protocol.md` covers:
- the consent text
- what is collected
- the duration
- how data is anonymised and deleted

I get faculty and student consent before any real lecture.

## Phase 7: Analytics, hardening and write-up

### Pilot dashboard and CSV export

- hotspots per lecture and generation success rate
- approval rate, mean edit distance and rejection reasons
- views per explanation and helpful rate
- **quiz accuracy, treatment vs control, with the difference and a 95% CI**
- "still confused" rate
- AI cost per lecture, and p50/p95 generation latency

All exports are anonymised.

### Observability

- Structured JSON logs with a request ID passed from Next.js to FastAPI.
- Every generation is traceable by item ID.

### End-to-end test

One Playwright test, with the AI provider faked:

> teacher uploads → student joins, marks → hotspot appears → explain → approve → student sees it

### README

- the problem
- a 20-second GIF
- an architecture diagram
- how the pipeline works
- **the ablation table and model comparison**
- **judge–human κ**
- **the pilot result (treatment vs control)**
- cost per lecture
- honest limitations: sample size, a single institution, self-reported "still confused", curated versus organic eval hotspots, and residual answer leakage
- run-locally steps
- a demo teacher account
- credit to the v1 collaborator
- "What I learned", left as a placeholder for me

---

## Minimum viable version (if time runs short)

**0 → 1 → 2 → 3 → 4 → 5** produces a complete, defensible project with the headline ablation table, the model comparison and judge agreement, and it does not depend on a pilot.

Phase 6 (pilot) and the pilot parts of Phase 7 are the upgrade from strong to exceptional. Start faculty outreach on day 1 so the pilot isn't the bottleneck.

## Definition of done

- [ ] One repo, CI green (lint, types, tests, schema drift, gitleaks), no secrets in history
- [ ] Secure participant identity, rate limits, ownership checks on every teacher route
- [ ] Region marking, live mode, QR join, heatmap with hotspot boxes
- [ ] Generation pipeline: validated JSON, repair retry, job worker, caching, versioning, cost cap and tracking
- [ ] Teacher review flow with full action logging
- [ ] Ablation over 3 context modes plus a 3-model comparison on ~40 blinded, hand-labelled hotspots, with Wilson CIs and McNemar tests
- [ ] Judge–human agreement reported as Cohen's κ
- [ ] (Exceptional) Pilot with a randomised holdout on at least one real lecture; dashboard and CSV export
- [ ] README with results, diagram, GIF, demo account and honest limitations

## Things Arnav does, not Claude Code

- Get the v1 collaborator's OK to port code, and credit them
- **Rotate the Neon password leaked in the v1 repo history** (if not done already)
- Create the new repo under `Arnav000`, plus the Neon and Vercel projects and API keys (D-053 dropped Cloudinary and Render)
- Get faculty agreement and student consent for a 2–3 lecture pilot
- **Check whether the university's ethics/IRB approval (or a formal exemption) is needed** for a randomised study with published results
- Run a recruited marking session with classmates, to get organic eval hotspots before any pilot
- Write `docs/eval_plan.md` hypotheses (Claude Code drafts, I finalise)
- Label the eval items, blinded: 5 conditions × ~40 hotspots ≈ **200 items × 4 fields**. Plan several hours for this.
- Write a transfer question for each hotspot used in the pilot (or have the teacher write them)
- Confirm the failure categories
- Write "What I learned"
