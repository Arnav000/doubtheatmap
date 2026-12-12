# DoubtHeatmap

Students mark the parts of each lecture slide that confused them. The teacher sees a heatmap of the class. In later phases, a vision model drafts explanations for the worst hotspots. The teacher reviews each draft before any student sees it, and every result is measured.

> **Status:** Phase 2 (hotspot detection) of 8. See [`docs/SPEC.md`](docs/SPEC.md) for the plan and [`docs/decisions.md`](docs/decisions.md) for why things are built the way they are.

## What works today (Phases 0 to 2)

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
  - With `AI_EXPLAIN_ENABLED=true`, "Explain this" and "Explain all hotspots on this slide" save a frozen snapshot of the hotspot. Generating explanations from snapshots arrives in Phase 3.
  - If the AI service is down, the heatmap keeps working and the hotspot panel says so.

> **Not yet verified end to end:** the real Cloudinary path, which runs upload → page images → the worker downloading the PDF → slide text filled in. It is covered by unit tests, and the worker is tested against a real migrated Postgres with a fake download, but it hasn't run against a live Cloudinary account yet.

## Layout

```
apps/web/       Next.js 16 (App Router): UI, auth, upload, lectures. Prisma 7.
services/ai/    FastAPI + SQLAlchemy: text-extraction worker, hotspot detection (internal API).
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

The two services share `INTERNAL_SECRET` (at least 32 characters). Next.js sends it to the AI service on every call; the browser never talks to the AI service. Set `AI_SERVICE_URL` and `INTERNAL_SECRET` in `apps/web/.env` too. Without Cloudinary keys, run the AI service with `WORKER_ENABLED=false`: hotspots work, text extraction doesn't.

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

CI runs all of the above against real Postgres databases that Prisma has migrated, including a race test that eight simultaneous taps still respect the 3-mark cap, and the hotspot rules (diagonal merging, the exact threshold boundary, whole-slide marks). It also runs a `gitleaks` secret scan.

## Credits

v1 was built with [ARIHANTJAIN2006](https://github.com/ARIHANTJAIN2006), in `Classroom-Doubt-Heatmap-`. v2 is a rewrite.

## What I learned

_To be written._
