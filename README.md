# DoubtHeatmap

Students mark the parts of each lecture slide that confused them. The teacher sees a heatmap of the class. In later phases, a vision model drafts explanations for the worst hotspots. The teacher reviews each draft before any student sees it, and every result is measured.

> **Status:** Phase 4 (teacher review) of 8. See [`docs/SPEC.md`](docs/SPEC.md) for the plan and [`docs/decisions.md`](docs/decisions.md) for why things are built the way they are.

## What works today (Phases 0 to 4)

- **Teacher accounts:** sign up, log in and log out.
  - Passwords are hashed with bcrypt.
  - Sessions are signed cookies.
  - Logins are rate-limited.
- **Lecture upload:**
  - The PDF goes straight from the browser to Cloudinary, with a server-signed upload.
  - The server then re-checks the file's type, size and page count.
  - The upload produces a join code and one slide per page.
- **Slide text:** the AI service reads each page's text in the background, and the lecture page shows its progress.
- **Students:** join with the code or a QR code, and get an anonymous server-issued ID.
  - They tap the spots on a slide that confuse them (up to 3 per slide), or mark the whole slide.
  - A tap shows as "saving" until the server confirms it, and marks are restored on reload.
- **Live mode:** the teacher presents from the lecture page and students' screens follow along. Outside live mode, students browse at their own pace.
- **Teacher heatmap:** a density overlay on each slide (unique students per grid cell, grid size adjustable), a bar chart of confused students per slide, and an active-student count. It refreshes every 3 seconds.
- **Hotspots:** the AI service finds clusters of grid cells that at least `max(3, 15% of active students)` marked, and the teacher sees them as numbered boxes on the slide.
  - Each hotspot shows its unique students and marks, including students who marked the whole slide.
  - If the AI service is down, the heatmap keeps working and the hotspot panel says so.
- **Explanation drafts** (with `AI_EXPLAIN_ENABLED=true`): "Explain this" freezes a hotspot and queues a job. A worker crops the region, calls the configured vision model (Claude or Gemini) and stores a draft: what the region shows, the likely confusion, an explanation of at most 120 words, and a 2-question quiz.
  - Drafts are shown only to the teacher. Students see nothing AI-generated yet (that's Phase 6).
  - Output is validated strictly, with one repair attempt. Refusals and invalid output are stored as failed drafts, with the raw output.
  - Identical requests reuse the earlier job instead of calling the model again.
  - Every call's tokens, cost and latency are recorded. Spend is capped per lecture ($2 by default), and the teacher sees it against the cap.
- **Teacher review:** one panel per hotspot, showing the crop the model saw, the draft, the quiz and the model's confidence. Drafts the model flagged for attention are highlighted.
  - **Approve, edit then approve, reject** (with a reason), or **regenerate**. Earlier attempts stay available under the newest.
  - Every action is logged. Edits store the model's text, the final text and a normalised edit distance.
  - A summary card shows hotspots, drafts generated, approved, rejected, approval rate, mean edit distance and AI cost.

> **Not yet verified against a real model:** generation runs end to end locally with a fake model (and the UI was checked that way), and both provider adapters are tested against fake SDK clients. No call to a real Claude or Gemini API has been made yet.

> **Not yet verified end to end:** the real Cloudinary path, which runs upload → page images → the worker downloading the PDF → slide text filled in. It is covered by unit tests, and the worker is tested against a real migrated Postgres with a fake download, but it hasn't run against a live Cloudinary account yet.

## Layout

```
apps/web/       Next.js 16 (App Router): UI, auth, upload, lectures. Prisma 7.
services/ai/    FastAPI + SQLAlchemy: text-extraction and generation workers, hotspot detection,
                versioned prompts (services/ai/prompts/), internal API.
prisma/         schema.prisma + migrations: the only source of truth for the database.
docs/           SPEC.md (phase plan), decisions.md (design decisions).
.github/        CI: lint, types, tests, build, schema-drift check, secret scan.
```

## Run it locally

You need Node 24+ and Python 3.12+. You also need a Postgres database (a Neon branch, or `npx prisma dev` for a local one) and a Cloudinary account.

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
cp .env.example .env          # same database and Cloudinary account as the web app
python -m venv .venv
.venv/Scripts/activate        # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --env-file .env --reload
```

The two services share `INTERNAL_SECRET` (at least 32 characters). Next.js sends it to the AI service on every call; the browser never talks to the AI service. Set `AI_SERVICE_URL` and `INTERNAL_SECRET` in `apps/web/.env` too. Without Cloudinary keys, run the AI service with `WORKER_ENABLED=false`: hotspots work, text extraction doesn't. Explanations need `AI_PROVIDER`, `AI_MODEL` and that provider's API key in `services/ai/.env`. Without them the drafts panel says generation isn't configured.

> **Local database note:** `npx prisma dev` runs PGlite, which serves one connection at a time. With both services pointed at it, a request now and then fails with a Postgres protocol error and succeeds on the next refresh. I've only seen this on `prisma dev`; CI's Postgres 17 runs both services' tests cleanly.

## Tests

```bash
# web (the mark-rule tests in tests/*.db.test.ts are skipped without a database;
# point TEST_DATABASE_URL at a throwaway database, because they empty it)
cd apps/web && npm run lint && npm run typecheck
TEST_DATABASE_URL=postgresql://... npm test

# ai (database tests need a database migrated with `npx prisma migrate deploy`)
cd services/ai && ruff check . && mypy app tests
TEST_DATABASE_URL=postgresql://... pytest
```

CI runs all of the above against real Postgres databases that Prisma has migrated, including a race test that eight simultaneous taps still respect the 3-mark cap, the hotspot rules (diagonal merging, the exact threshold boundary, whole-slide marks), and the generation pipeline with a fake model (repair, refusals, retries with backoff, crash recovery, caching, the cost cap). It also runs a `gitleaks` secret scan.

## Credits

v1 was built with [ARIHANTJAIN2006](https://github.com/ARIHANTJAIN2006), in `Classroom-Doubt-Heatmap-`. v2 is a rewrite.

## What I learned

_To be written._
