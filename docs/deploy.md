# Deploying DoubtHeatmap

The setup the spec names: Vercel (web), Render (AI service), Neon (Postgres), Cloudinary (PDFs and slide images). This page says which plan, region and setting to pick for each, and why. Everything runs on free plans; the only spend is the model.

## The choices

| Piece | Pick | Why |
|---|---|---|
| Region | Singapore everywhere: Neon `aws-ap-southeast-1`, Render `singapore`, Vercel `sin1` | The students are in India. Every page load makes several database queries and an AI-service call, so the three must sit together; Singapore is the closest region all three offer. |
| Neon | Free plan, Postgres 17, one project | Postgres 17 is what CI tests against. |
| Render | Free web service, from `render.yaml` | It sleeps after 15 minutes without requests. That is what keeps Neon free (below). |
| Vercel | Hobby, root directory `apps/web` | `apps/web/vercel.json` pins the functions to `sin1`; the default is Washington (`iad1`). |
| Cloudinary | Free plan | Slides are delivered as JPEG renders of PDF pages, and the AI service fetches PDFs through the signed Admin API. |
| Model | `gemini-3.5-flash-lite`, cost cap $2 per lecture | The eval plan's default model. Change it once the eval has picked one. |

### Why Render's free plan, not an always-on one

The AI service's two worker threads check the database every 2 seconds. While the service is awake, Neon's compute therefore never scales to zero, and a compute that never sleeps uses about 0.25 CU × 730 h ≈ 180 CU-hours a month. Neon's free plan has 100 per project; past that, the compute stops until next month.

On Render's free plan the service sleeps after 15 idle minutes, the polling stops, and Neon scales to zero 5 minutes later. The two sleep together and wake together. The cost is a cold start: the first request after a quiet spell waits about a minute. Meanwhile the heatmap still works, and the hotspot panel says the AI service is unavailable.

**Before a lecture, open its teacher page a minute early.** Once a lecture runs, the teacher page asks for hotspots every 3 seconds, which keeps the service awake.

An always-on Render plan would also need Neon's paid plan (about 180 CU-hours at $0.106 each, roughly $19 a month). That's only worth it if cold starts get in the way during the pilot.

### Two connection strings

Neon gives each database two URLs: a pooled one (host contains `-pooler`) and a direct one.

- **Vercel: the pooled URL.** Serverless functions open many short connections, and the pooler absorbs them.
- **Render and migrations: the direct URL.** The AI service keeps its own connection pool, and psycopg uses server-side prepared statements, which a transaction pooler can break. `prisma migrate deploy` also needs a direct connection.

## Setup, in order

### 1. Neon

1. Create a project `doubtheatmap`: Postgres 17, region AWS Asia Pacific (Singapore).
2. Copy both connection strings, the pooled one and the direct one.
3. From `apps/web` on your machine, create the tables with the direct URL:
   ```
   DATABASE_URL="<direct url>" npx prisma migrate deploy
   ```
   Run this again whenever a commit adds a migration. Do it before that commit deploys. It's kept out of the Vercel build so that preview deploys never migrate production.

Optional: a Neon branch called `dev` for local work in place of `npx prisma dev`. It takes many connections, so both services and the end-to-end test run against it. Never point `TEST_DATABASE_URL` at it, or at `main`: the tests empty the database. Give tests a branch of their own.

### 2. Cloudinary

1. Sign up on the free plan. Note the cloud name, API key and API secret (Settings → API Keys).
2. Nothing else to configure: uploads are signed by the server, so no upload preset is needed.
3. If slide images fail to load after an upload (HTTP 401 on `res.cloudinary.com`), enable **Settings → Security → Allow delivery of PDF and ZIP files**. Free accounts block PDF delivery by default. Rendering pages as JPEG shouldn't need this, but it has never been tested against a live account.

### 3. Secrets

Make three long random strings. Never commit them.

```
node -e "console.log(require('crypto').randomBytes(48).toString('base64url'))"
```

- `SESSION_SECRET`: Vercel only.
- `PARTICIPANT_SECRET`: Vercel only.
- `INTERNAL_SECRET`: the same value on both Vercel and Render.

### 4. Model key and a spending limit

1. Create a Gemini API key in Google AI Studio.
2. **Set a monthly budget on its Google Cloud project.** The per-lecture cap stops runaway spend on one lecture, but sign-up is open, so anyone can make an account and lectures. The provider's budget is the only limit on total spend.

Before the first real call, do the two checks in D-026 and D-027:
- confirm Gemini's prices in `services/ai/app/pricing.py`;
- confirm that temperature 0.2 and `additionalProperties: false` are still right for this model.

### 5. Render (AI service)

1. **New → Blueprint**, pick the repo. Render reads `render.yaml`.
2. Fill in the secrets it asks for:
   - `DATABASE_URL`: the **direct** Neon URL.
   - `INTERNAL_SECRET`.
   - The three Cloudinary values.
   - `GEMINI_API_KEY`.
3. After the deploy, `https://<service>.onrender.com/health` should return `{"status": "ok"}`.

### 6. Vercel (web app)

1. Import the repo. Set **Root Directory** to `apps/web`.
2. Leave "Include files outside the root directory" on: the Prisma schema lives in `prisma/` at the repo root.
3. Node.js version 24.
4. Environment variables (Production):
   - `DATABASE_URL`: the **pooled** Neon URL.
   - `SESSION_SECRET` and `PARTICIPANT_SECRET`.
   - `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY` and `CLOUDINARY_API_SECRET`.
   - `AI_SERVICE_URL`: `https://<service>.onrender.com`.
   - `INTERNAL_SECRET`.
   - `AI_EXPLAIN_ENABLED`: `true` (leave it unset to run the heatmap without AI).
5. Leave `CLOUDINARY_API_PREFIX` unset. It's for the end-to-end test only.

### 7. Smoke test, then the demo account

1. Sign up as a teacher on the deployed site and upload a short PDF. The slides should appear, and the lecture page should show slide-text progress.
2. Join from a phone with the code, and mark a spot from three browsers. A hotspot box should appear for the teacher.
3. Click "Explain this", and approve the draft. The student should see the "?".
4. Look at the lecture's dashboard. The cost should be a few cents.

For the demo account:
- Sign up with an address you control, made only for this.
- Upload a deck you're free to share, and run the step above so it has an approved explanation.
- The README's demo section gets the URL and that login, but only once the spending limit from step 4 is set. A public login can generate explanations.

## Not covered

- Custom domains.
- Error monitoring.
- Backups beyond what Neon keeps by default.
- A CI job that runs migrations.

Add each one when it's needed.
