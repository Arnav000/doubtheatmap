# DoubtHeatmap

In a lecture, most students who are lost say nothing. The teacher finds out at the exam. DoubtHeatmap lets students tap the part of a slide that confused them, as the lecture runs. The teacher sees a heatmap of the class. For the worst hotspots, a vision model drafts an explanation and a short quiz. The teacher reviews each draft, and students see only what the teacher approves. Every part of this is measured: an offline evaluation of the model's output, and a randomised classroom pilot of whether the explanations help.

<!-- GIF: to record. Add a ~20 second screen capture here (teacher heatmap, Explain, approve, student view), then link the file. Do not link it until it exists in the repo. -->
GIF: to record.

> **Status:** Phase 7 (analytics, hardening and write-up) of 8. See [`docs/SPEC.md`](docs/SPEC.md) for the plan and [`docs/decisions.md`](docs/decisions.md) for why things are built the way they are.

## Architecture

```mermaid
flowchart LR
    B[Browser]
    BL[(Vercel Blob<br/>PDFs and slide images)]
    subgraph WEB[apps/web: Next.js and Prisma]
        W[auth, marks, heatmap,<br/>teacher review, student view,<br/>pilot dashboard]
    end
    PG[(Postgres)]
    subgraph AI[services/ai: FastAPI]
        API[internal API<br/>hotspot detection]
        PR[slide preparation<br/>PDF pages to JPEGs and text]
        GD[generation drain<br/>context bundle, validation,<br/>one repair retry]
    end
    M[Model provider<br/>Claude or Gemini]

    B -->|pages and API routes| W
    B -->|direct PDF upload, server-issued token| BL
    W -->|Prisma| PG
    W -->|internal HTTP<br/>X-Internal-Secret, X-Request-Id| API
    W -->|after upload| PR
    W -->|after a teacher queues jobs| GD
    PR -->|reads PDF, writes JPEGs| BL
    PR --> PG
    API -->|queues job| PG
    PG -->|FOR UPDATE SKIP LOCKED| GD
    GD -->|image crop and slide text| M
```

The browser never talks to the AI service. Next.js checks the session and ownership, then calls it with a shared secret and a fresh request id. The job queue is a table in Postgres, so there is no broker to run, and nothing runs in the background: both services are Vercel functions, and work happens inside requests (D-053).

## How the pipeline works

1. Students mark spots on slides. A server-issued anonymous ID identifies each student, and each slide takes at most 3 marks per student.
2. The AI service turns marks into a grid of unique students per cell and finds clusters of cells that at least `max(3, 15% of active students)` marked. These are the hotspots.
3. The teacher clicks Explain on a hotspot. The service recomputes that hotspot itself (the browser sends only grid cells), freezes it as a snapshot and queues a generation job in one transaction. Nothing is generated unless a teacher asks.
4. Next.js then asks the AI service to drain the queue. The drain claims the job, crops the region (with 10% padding) and builds a context bundle for the configured mode: the crop only, the crop and the whole slide, or those plus the neighbouring slides' text. Slide text goes into the prompt as data.
5. The model is called with a versioned prompt (`services/ai/prompts/explain_v1.md`). The reply is checked against the JSON schema, then by Pydantic (at most 120 words, exactly 2 quiz items, and so on). If it fails, there is one repair attempt. Refusals and output still invalid after repair are stored as failed drafts, with the raw output.
6. The result is a draft: what the region shows, the likely confusion, an explanation and a 2-question quiz. Every call's tokens, cost and latency are recorded, and spend is capped per lecture. Identical requests reuse the earlier job.
7. The teacher approves, edits then approves, rejects or regenerates. Every action is logged, with the edit distance from the model's text.
8. Students see an approved explanation as a "?" on its region.

## Features

- **Teacher accounts:** sign up, log in and log out.
  - Passwords are hashed with bcrypt.
  - Sessions are signed cookies.
  - Logins are rate-limited.
- **Lecture upload:**
  - The PDF goes straight from the browser to Vercel Blob, with a short-lived upload token the server issues for the teacher's own folder.
  - The server then re-checks the file's type and size, and the AI service checks the page count.
  - In the same request, the AI service renders every page to a JPEG and reads its text, so the lecture is complete when the upload returns. The upload produces a join code and one slide per page.
- **Students:** join with the code or a QR code, and get an anonymous server-issued ID.
  - They tap the spots on a slide that confuse them (up to 3 per slide), or mark the whole slide.
  - A tap shows as "saving" until the server confirms it, and marks are restored on reload.
- **Live mode:** the teacher presents from the lecture page and students' screens follow along. Outside live mode, students browse at their own pace.
- **Teacher heatmap:** a density overlay on each slide (unique students per grid cell, grid size adjustable), a bar chart of confused students per slide, and an active-student count. It refreshes every 3 seconds.
- **Hotspots:** shown as numbered boxes on the slide, with their unique students and marks (including students who marked the whole slide). If the AI service is down, the heatmap keeps working and the hotspot panel says so.
- **Explanation drafts** (with `AI_EXPLAIN_ENABLED=true`): described in the pipeline above. Drafts are shown only to the teacher until approved.
- **Teacher review:** one panel per hotspot, showing the crop the model saw, the draft, the quiz and the model's confidence. Drafts the model flagged for attention are highlighted. Earlier attempts stay available under the newest. A summary card shows hotspots, drafts generated, approved, rejected, approval rate, mean edit distance and AI cost.
- **Students see approved explanations:** tapping the "?" shows the explanation, then the teacher's own check question if they wrote one (required in a study), then the AI's two questions, a "did this help?" vote and an "I'm still confused" button.
- **Randomised pilot:** the teacher can run a lecture as a study. For each student and region, a hash of the two ids puts the student in the explanation group or a questions-only group. The server decides what each group is sent, the teacher's question is always answered first, and what students saw is frozen while the study runs. Protocol and consent text: [`docs/pilot_protocol.md`](docs/pilot_protocol.md).
- **Pilot dashboard** (`/teacher/lectures/<id>/dashboard`): hotspots, generation success rate, approval rate, edit distance, rejection reasons, views and helpful rate, "still confused" rate, treatment against control with a 95% interval, AI cost, and p50/p95 latency. It has an anonymous CSV export (students are numbered afresh in each export, with no participant ids or times). It uses the same code as the pilot report (D-050).
- **Structured logs:** one JSON object per line in both services. Next.js sends an `X-Request-Id` on each call to FastAPI, and every log line of that request carries it. Generation is traced by job, hotspot and explanation ids (D-049).
- **Offline evaluation tooling** (`services/ai/eval/`): freeze a set of real hotspots, run each condition (context mode and model) through the production pipeline, label the outputs blind, grade them with an LLM judge, and report rates with 95% Wilson intervals, paired McNemar tests and judge–human agreement (Cohen's κ). The plan and hypotheses were committed before any run: [`docs/eval_plan.md`](docs/eval_plan.md).

> **Verified against a real model: Gemini only.** On the live deployment, Gemini (`gemini-3.5-flash-lite`) drafted an explanation and quiz for a real hotspot, in 3.9 s, for $0.0019. The Claude adapter has only been tested against a fake SDK client.

> **Verified on the live deployment:** upload to Vercel Blob, slide rendering, students marking from several phones, hotspots, generation through the drain, approval, and a student opening and voting on the explanation.

## Results

None of these has been run yet. Each section gives the command that will produce it. No number below is a result.

### Ablation: context mode (conditions 1 to 3)

Not run yet. Run `python -m eval.report` after steps 1 to 5 under "Offline evaluation" below. Conditions are defined in [`docs/eval_plan.md`](docs/eval_plan.md).

| Condition | Context mode | Correct (k/n, 95% Wilson) | Generation failures |
|---|---|---|---|
| 1 | `crop_only` | not run yet | not run yet |
| 2 | `crop_full` | not run yet | not run yet |
| 3 | `crop_full_neighbours` | not run yet | not run yet |

Tests: exact McNemar, paired by hotspot, raw and Holm-adjusted p-values.

### Model comparison (conditions 3 to 5)

Not run yet. Same command. The comparison uses `crop_full_neighbours`, fixed in advance.

| Condition | Model | Correct (k/n, 95% Wilson) | Mean cost per item | Mean latency |
|---|---|---|---|---|
| 3 | default model | not run yet | not run yet | not run yet |
| 4 | second model | not run yet | not run yet | not run yet |
| 5 | third model (open-weights) | not run yet | not run yet | not run yet |

### Judge–human agreement (Cohen's κ)

Not run yet. Needs the blinded human labels and `python -m eval.judge` (steps 3 and 4 below), then `python -m eval.report`.

### Pilot: treatment against control

Not run yet. After the lectures have run as a study, from `services/ai`:

```
python -m eval.pilot --lectures <id> [<id> ...]
```

It writes `eval/results/pilot_<ids>/report.md`: the difference in accuracy on the teacher's transfer question, with a cluster-bootstrap 95% interval over students.

### Cost per lecture

Not run yet. Each lecture's recorded AI cost is on its pilot dashboard (`/teacher/lectures/<id>/dashboard`) and in the review summary card. The offline report gives mean cost per item per condition.

## Limitations

- **Sample size.** The eval set is about 40 hotspots, so one item is about 2.5 points. The pilot will have 2 to 3 lectures and is probably underpowered. A null result will be reported as one.
- **One institution.** The pilot students come from one university, a few courses and a few teachers. The results may not carry over.
- **Self-reported "still confused".** It is a button students choose to press. It is not a measure of understanding, which is why accuracy on the teacher's check question is the primary outcome.
- **Curated against organic hotspots.** Some eval hotspots are boxes drawn by hand, not places real students got stuck. Each item records its source, and the report will give the mix.
- **Residual answer leakage.** The AI quiz rationales restate the explanation, so they would leak the treatment into control answers. The server therefore locks the AI's questions until the teacher's transfer question is answered (D-046). The leakage still affects the AI-question accuracy, so that is a secondary outcome, and a student who sees a rationale after answering can carry it to later questions.
- **Students enter the pilot data only when they open a marker.** The "?" looks the same in both groups (D-046), but a student who never opens it contributes no answers. Open and answer counts are reported per group, so a gap would show.
- **One labeller.** Arnav labelled the eval items and also built the system. Blinding reduces the bias but does not remove it. Details in the eval plan.

## Layout

```
apps/web/       Next.js 16 (App Router): UI, auth, upload, lectures, review, dashboard. Prisma 7.
services/ai/    FastAPI + SQLAlchemy: slide preparation, the generation queue, hotspot detection,
                versioned prompts (services/ai/prompts/), internal API.
services/ai/eval/  The offline evaluation CLI and the pilot analysis. Results go in services/ai/eval/results/.
prisma/         schema.prisma + migrations: the only source of truth for the database.
docs/           SPEC.md (phase plan), decisions.md (design decisions), eval_plan.md (pre-registration),
                pilot_protocol.md.
.github/        CI: lint, types, tests, build, schema-drift check, secret scan.
```

## Demo

Live: **https://doubtheatmap-web.vercel.app** (Vercel and Neon, Singapore). Sign up as a teacher and upload a PDF, then join from a phone with the lecture's code. How it's deployed: [`docs/deploy.md`](docs/deploy.md).

## Run it locally

You need Node 24+ and Python 3.12+. You also need a Postgres database (a Neon branch, or `npx prisma dev` for a local one) and a Vercel Blob store (free on Vercel's Hobby plan; its read-write token works from localhost).

**Web app** (http://localhost:3000):

```bash
cd apps/web
cp .env.example .env          # then fill in the values
npm install                   # also generates the Prisma client
npx prisma migrate deploy     # creates the tables
npm run dev
```

**AI service** (http://localhost:8000/health):

```bash
cd services/ai
cp .env.example .env          # same database and Blob token as the web app
uv venv                       # or: python -m venv .venv
.venv/Scripts/activate        # macOS/Linux: source .venv/bin/activate
uv pip install -e ".[dev]"    # or: pip install -e ".[dev]"
uvicorn app.main:app --env-file .env --reload
```

The two services share `INTERNAL_SECRET` (at least 32 characters). Next.js sends it to the AI service on every call; the browser never talks to the AI service. Set `AI_SERVICE_URL` and `INTERNAL_SECRET` in `apps/web/.env` too. Uploads need `BLOB_READ_WRITE_TOKEN` in both `.env` files. Explanations need `AI_PROVIDER`, `AI_MODEL` and that provider's API key in `services/ai/.env`. Without them the drafts panel says generation isn't configured.

> **Local database note:** `npx prisma dev` runs PGlite, which serves one connection at a time. With both services pointed at it, a request now and then fails with a Postgres protocol error and succeeds on the next refresh. I've only seen this on `prisma dev`; CI's Postgres 17 runs both services' tests cleanly.

## Tests

Run every lint, type and test check for both services at once:

```bash
node scripts/check.mjs        # or "web" / "ai" for one service
```

It prints one line per check and the full output of any that fail. With `TEST_DATABASE_URL` set, the two test suites take turns, because they empty the same database. The checks one by one:

```bash
# web (the mark-rule tests in tests/*.db.test.ts are skipped without a database;
# point TEST_DATABASE_URL at a throwaway database, because they empty it)
cd apps/web && npm run lint && npm run typecheck
TEST_DATABASE_URL=postgresql://... npm test

# ai (database tests need a database migrated with `npx prisma migrate deploy`)
cd services/ai && ruff check . && mypy app eval tests
TEST_DATABASE_URL=postgresql://... pytest
```

CI runs all of the above against real Postgres databases that Prisma has migrated, including a race test that eight simultaneous taps still respect the 3-mark cap, the hotspot rules (diagonal merging, the exact threshold boundary, whole-slide marks), and the generation pipeline with a fake model (repair, refusals, retries with backoff, crash recovery, caching, the cost cap). It also runs a `gitleaks` secret scan.

### End-to-end test

One Playwright test walks the whole path with the AI provider faked: teacher uploads, student joins and marks, hotspot appears, teacher explains and approves, student sees the explanation. From `apps/web`:

```bash
NEXT_PUBLIC_VERCEL_BLOB_API_URL=https://127.0.0.1:4011/api/blob npm run build
npx playwright test
```

It needs two environment variables:

- `E2E_DATABASE_URL`: a migrated Postgres. It must allow several connections, so not the single-connection `prisma dev` database.
- `E2E_PYTHON`: the path to the AI service's Python interpreter.

The test starts three servers itself: the built app on :3100, the AI service with a fake model on :8100 (`services/ai/tests/e2e_server.py`), and a fake Vercel Blob API (`apps/web/e2e/fake-blob.mjs`): plain HTTP on :4010 for the two servers, and HTTPS with a throwaway self-signed certificate on :4011 for the browser, which streams its upload and so needs HTTP/2. The build bakes the browser's Blob address in, hence the variable above.

## Offline evaluation

Run from `services/ai`, with `DATABASE_URL` and the providers' API keys set. Every paid command prints a cost estimate and stops at `--max-cost` (default $5 per command). Re-running a command resumes it.

```bash
# 1. Freeze the eval set (about 40 hotspots). Organic hotspots come from lectures students marked;
#    curated.csv (columns: lecture_id,slide_number,x,y,w,h, normalised 0..1) adds hand-drawn boxes.
python -m eval.export --lectures <id> [<id> ...] [--curated curated.csv] --out eval/data/hotspots.jsonl

# 2. Run the five conditions in docs/eval_plan.md, for example:
python -m eval.run --set eval/data/hotspots.jsonl --mode crop_only --provider gemini --model gemini-3.5-flash-lite

# 3. Make the blinded sheet, then serve it and open http://localhost:8765/label_sheet.html.
#    Labels autosave in the browser; download labels.csv at the end of every session
#    ("Load labels.csv" restores them).
python -m eval.label --set eval/data/hotspots.jsonl --runs eval/results/run_*.jsonl
python -m http.server 8765 --bind 127.0.0.1 -d eval/data

# 4. Grade with the LLM judge: not one of the compared models, and another family where possible.
#    About 200 outputs: raise --max-cost if the printed estimate is above $5.
python -m eval.judge --set eval/data/hotspots.jsonl --runs eval/results/run_*.jsonl --provider claude --model <judge model>

# 5. Copy labels.csv and labels_key.json into eval/results/, then:
python -m eval.report --runs eval/results/run_*.jsonl --labels eval/results/labels.csv \
    --key eval/results/labels_key.json --judge eval/results/judge_*.jsonl
```

`eval/data/` is gitignored, because it holds the slide images. Run, judge and report files and the finished labels are committed in `eval/results/`.

### Pilot analysis

After the lectures run as a study (from `services/ai`), pooled into one estimate:

```
python -m eval.pilot --lectures <id> [<id> ...]    # needs DATABASE_URL; writes eval/results/pilot_<ids>/report.md
```
## What I learned

- **Serverless removes the background worker, so design for that first.** My first plan had a worker thread that picked up generation jobs. On Vercel nothing runs between requests, so jobs now run inside a "drain" request that the app fires after the teacher clicks Explain. A Postgres advisory lock makes sure only one drain runs at a time. Once I designed for that limit, the system got simpler: one fewer process to deploy, monitor and pay for.
- **Time limits only hold if you add up the worst case.** A function gets 300 seconds. My first design could overrun that, because the model SDKs retry on their own and each retry can wait a full timeout. Setting a 60 s timeout with no SDK retries, and a 10 s window to claim the next job, made the worst case about 165 s. I count waits now, not just successful calls.
- **The end-to-end test found a bug that unit tests and mocks couldn't.** Uploads stuck at 0% in the browser because Vercel Blob's streaming upload needs HTTP/2, and my fake Blob server only spoke HTTP/1.1. A real browser against a realistic fake found it before users did.
- **A user saying "it's slow" didn't mean the system was slow.** In the first live test, generation felt stuck. The logs showed Gemini answered in 3.9 s, and the draft was already further down the page. The message by the button still said "Generating…". The fix was one line of text, but finding it took logs with request IDs on both services.
- **Deployment settings can silently differ from config files.** The region in `vercel.json` was ignored, so functions first ran in Mumbai while the database was in Singapore. A missing secret also crashed startup, which took down the health check along with everything else. I now verify a deployment from its logs and metadata, not from what the config says.
- **Keeping a human in the loop made the AI part cheap and safe to ship.** Students only see explanations the teacher approved, and generation happens only when a teacher asks for it. With that, a real explanation costs about $0.002, and a lecture's spend is capped at $2.
