# Deploying DoubtHeatmap

One account: Vercel runs the web app, the AI service and Blob storage, and the Postgres database is Neon, created from Vercel's Marketplace, so there is no separate sign-up or bill. Plus a model API key. Everything runs on free plans; the only spend is the model. Why this setup: D-053 in [`decisions.md`](decisions.md).

## The choices

| Piece | Pick | Why |
|---|---|---|
| Region | Singapore: Neon `aws-ap-southeast-1`, Vercel `sin1` | The students are in India. Every page load makes several database queries and an AI-service call, so everything sits together in the closest region both offer. |
| Neon (from Vercel's Marketplace) | Free plan, Postgres 17, one database | Postgres 17 is what CI tests against. Nothing polls the database, so it scales to zero between lectures. |
| Vercel, web | Hobby project, root directory `apps/web` | `apps/web/vercel.json` pins the functions to `sin1`. |
| Vercel, AI service | Hobby project, root directory `services/ai` | `services/ai/vercel.json` pins `sin1` and lets requests run 300 s (slide preparation, generation). Vercel finds the FastAPI app in `app/main.py` itself. |
| Vercel Blob | One public store in `sin1`, connected to both projects with a read-write token | The uploaded PDFs and the slide JPEGs. Stores default to Washington (`iad1`), and preparing a deck writes one file per page from Singapore. |
| Model | `gemini-3.5-flash-lite`, cost cap $2 per lecture | The eval plan's default model. Change it once the eval has picked one. |

### Free-plan headroom

Vercel Blob's Hobby allowance includes 2,000 advanced operations a month (uploads count), 10 GB of transfer and 1 GB of storage. Each lecture costs one upload for the PDF and one per page, so a 30-page deck uses 31. That allows about 60 such lectures a month. Students load each slide JPEG (about 40 KB) once, so 50 students on a 30-page deck use about 60 MB of transfer. Uploads are the limit to watch: the project's Usage page shows both.

### Two connection strings

Neon gives each database two URLs: a pooled one (host contains `-pooler`) and a direct one.

- **Both Vercel projects: the pooled URL.** Functions open many short connections, and the pooler absorbs them. The AI service turns off server-side prepared statements for this.
- **Migrations: the direct URL.** `prisma migrate deploy` needs a direct connection.

## Setup, in order

### 1. The database (Neon, inside Vercel)

1. In the Vercel dashboard: **Storage → Create Database → Neon**. Free plan, region Singapore, name `doubtheatmap`. Vercel creates the Neon account for you.
2. Don't connect it to a project yet (the projects come in steps 4 and 5). Open the database and copy both connection strings from its page: `DATABASE_URL` (pooled, host contains `-pooler`) and `DATABASE_URL_UNPOOLED` (direct).
3. From `apps/web` on your machine, create the tables with the direct URL:
   ```
   DATABASE_URL="<DATABASE_URL_UNPOOLED value>" npx prisma migrate deploy
   ```
   Run this again whenever a commit adds a migration. Do it before that commit deploys. It's kept out of the build so that preview deploys never migrate production.

Never point `TEST_DATABASE_URL` at this database or a branch you care about: the tests empty it.

### 2. Secrets

Make three long random strings. Never commit them.

```
node -e "console.log(require('crypto').randomBytes(48).toString('base64url'))"
```

- `SESSION_SECRET`: web project only.
- `PARTICIPANT_SECRET`: web project only.
- `INTERNAL_SECRET`: the same value in both projects.

### 3. Model key and a spending limit

1. Create a Gemini API key in Google AI Studio.
2. **Set a monthly spend cap on its AI Studio project** (the project's Spend page). The per-lecture cap stops runaway spend on one lecture, but sign-up is open, so anyone can make an account and lectures. The provider's cap is the only limit on total spend. It takes effect about 10 minutes late, so set it with room to spare.

Before the first real call, do the two checks in D-026 and D-027:
- confirm Gemini's prices in `services/ai/app/pricing.py`;
- confirm that temperature 0.2 and `additionalProperties: false` are still right for this model.

### 4. Vercel: the AI service

1. **Add New → Project**, import the repo. Set **Root Directory** to `services/ai`. Vercel detects FastAPI.
2. Environment variables (Production):
   - `DATABASE_URL`: the **pooled** Neon URL. (Or connect the database to the project from its Storage tab, which sets `DATABASE_URL` to the pooled URL itself.)
   - `INTERNAL_SECRET`.
   - `AI_PROVIDER`: `gemini`. `AI_MODEL`: `gemini-3.5-flash-lite`. `AI_COST_CAP_USD`: `2.00`.
   - `GEMINI_API_KEY`.
3. Create the Blob store in Singapore and connect it to this project **with a read-write token**. A store connection uses OIDC by default and adds no `BLOB_READ_WRITE_TOKEN`, but the upload token endpoint and the AI service both need one. With the Vercel CLI, from any folder:
   ```
   npx vercel blob create-store doubtheatmap --access public --region sin1
   npx vercel storage connect doubtheatmap --project <ai project> --auth token --add-rw-token --yes
   ```
4. Deploy. `https://<ai project>.vercel.app/health` should return `{"status": "ok"}`.
5. **Settings → Deployment Protection:** leave Vercel Authentication on for preview deploys only. The production URL must answer the web app's server-to-server calls; `INTERNAL_SECRET` guards every route but `/health`.

### 5. Vercel: the web app

1. Import the same repo again as a second project. Set **Root Directory** to `apps/web`.
2. Leave "Include files outside the root directory" on: the Prisma schema lives in `prisma/` at the repo root.
3. Node.js version 24.
4. Connect the Blob store here too, with its own read-write token, then check both projects have one:
   ```
   npx vercel storage connect doubtheatmap --project <web project> --auth token --add-rw-token --yes
   npx vercel storage status doubtheatmap
   ```
5. Environment variables (Production):
   - `DATABASE_URL`: the **pooled** Neon URL. (Or connect the database to the project from its Storage tab, which sets `DATABASE_URL` to the pooled URL itself.)
   - `SESSION_SECRET` and `PARTICIPANT_SECRET`.
   - `AI_SERVICE_URL`: `https://<ai project>.vercel.app`.
   - `INTERNAL_SECRET`.
   - `AI_EXPLAIN_ENABLED`: `true` (leave it unset to run the heatmap without AI).
6. Leave `NEXT_PUBLIC_VERCEL_BLOB_API_URL` and `VERCEL_BLOB_API_URL` unset. They're for the end-to-end test only.

### 6. Smoke test, then the demo account

1. Sign up as a teacher on the deployed site and upload a short PDF. The upload waits while the slides are prepared, then opens the lecture with every slide shown.
2. Join from a phone with the code, and mark a spot from three browsers. A hotspot box should appear for the teacher.
3. Click "Explain this", and approve the draft. The student should see the "?".
4. Look at the lecture's dashboard. The cost should be a few cents.

If step 1 fails with "Couldn't prepare the slides", read the AI project's logs (Vercel → the project → Logs). It's the first live run of FastAPI's startup code on Vercel.

For the demo account:
- Sign up with an address you control, made only for this.
- Upload a deck you're free to share, and run the steps above so it has an approved explanation.
- The README's demo section gets the URL and that login, but only once the spending cap from step 3 is set. A public login can generate explanations.

## Not covered

- Custom domains.
- Error monitoring.
- Backups beyond what Neon keeps by default.
- A CI job that runs migrations.
- Removing a deleted lecture's files from Blob. Nothing deletes lectures yet.
- Private PDFs. The store is public: anyone with a file's URL can open it. URLs hold the teacher's id and a random UUID, and only the teacher's own pages show them. Slide images were already public under Cloudinary; the PDF was private there.

Add each one when it's needed.
