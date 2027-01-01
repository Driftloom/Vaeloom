# Showcase Deploy Runbook (single region)

Goal: one public URL a profile visitor can open — API + web + managed
Postgres, seeded demo account, nothing else. This repo intentionally ships
no cloud account, secrets, or Terraform state; those stay with the owner.

## Shape

| Piece | Choice | Why |
| --- | --- | --- |
| Region | One (owner's nearest) | RLS/GUC invariants assume one writer; multi-region is deferred (see `TODOS.md`) |
| Postgres | Managed PG 16 with pgvector (RDS/Cloud SQL/Neon-class) | RLS + rollback proof (`pnpm verify:pg`) only mean something on real PG |
| API | Container from `apps/api/Dockerfile` | The image CI builds and scans. (`infra/docker/api.Dockerfile` is a stale NestJS-era leftover — do not use it.) |
| Web | Container from `apps/web/Dockerfile` | Sets `CI=true` in its build stage, so `output: 'standalone'` engages inside the image build, identically local and CI. (`infra/docker/web.Dockerfile` lacks that and cannot build standalone.) |
| Redis | Managed Redis (or omit for demo: in-memory fallback) | Rate limits fail open without it, by design — visible in metrics |
| Object storage | Managed S3-compatible bucket | Document store; MinIO locally |

## Steps

1. **Provision** managed Postgres in one region; note the internal URL.
2. **Secrets** — generate fresh values on the target machine, never copy
   from `.env` files: `JWT_SECRET` and `ENCRYPTION_KEY` (32+ chars),
   `DATABASE__URL`, `REDIS__URL`, `STORAGE_*`. Full key list:
   `.env.production.template`. Two distinct guards, do not conflate them:
   cloud credentials never live in local `.env` files (storage policy —
   nothing enforces it but the operator), and `ALLOW_REMOTE_DDL` gates
   only the Alembic *target hostname* (step 3).
3. **Migrate (deploy environment only)** — Alembic's remote-host guard
   refuses a non-local target unless `ALLOW_REMOTE_DDL=1` (or `CI=true`)
   is set in the *deploy* environment. For a manual CLI migration, set it
   for this step only, never on a workstation:

   ```bash
   cd apps/api
   ALLOW_REMOTE_DDL=1 uv run alembic upgrade head   # 82 revisions, head 0082
   ```

   Run it from `apps/api/` (where `alembic.ini` lives), not the repo root.
   The API image runner also sets `ENV ALLOW_REMOTE_DDL=1` explicitly because
   its default CMD runs `alembic upgrade head` before uvicorn; the guard still
   protects workstation/CLI usage.
4. **Build & start** the two images behind the platform's TLS terminator.
   Build locally (or in your own registry pipeline) — the repo's CI `Docker
   Build` checks are verification only (`push: false`, no artifact to pull):

   ```bash
   cd ../..   # return to the repository root from apps/api
   docker build -f apps/api/Dockerfile -t vaeloom-api apps/api
   docker build -f apps/web/Dockerfile -t vaeloom-web .
   ```

   Verified locally 2026-12-10: the web image builds and serves
   (`/login` 200, static chunks 200) after fixing its standalone
   `CMD`/static paths to the monorepo layout (`apps/web/server.js`).
   The API image also builds locally (2026-12-10) after two fixes:
   `alembic.ini` is copied into the image (its CMD previously died with
   "No 'script_location' key") and `email-validator` is a main
   dependency (`schemas/auth.py` imports it at runtime). Verified on
   the rebuilt image: `from api.main import app` imports clean, and
   `alembic current` resolves config (fails only on the absent DB
   connection, expected until step 3 provisions Postgres). Apt uses
   HTTPS sources (some dev networks block `http://deb.debian.org`).
   `docker compose -f
   docker-compose.prod.yml config` validates with dummy values for the
   four required vars (`POSTGRES_PASSWORD`, `REDIS_PASSWORD`,
   `STORAGE_ACCESS_KEY`, `STORAGE_SECRET_KEY`) and `.env.production`
   copied from the template.
   Web must be able to reach the API from the *browser*: either serve both
   from one origin (reverse-proxy `/api/*` to the API service — CSP
   `connect-src 'self'` admits it), or set `NEXT_PUBLIC_API_URL` to the
   API's https origin for the web build — the web middleware admits
   exactly that configured origin to `connect-src`. `ALLOWED_ORIGINS` on
   the API does **not** change the browser policy; omitting both leaves
   CSP silently blocking every API call (no console row, no network row).
5. **Health checks (after the API is up)** — `/health`, `/health/ready`.
6. **Seed demo** — run the seed with `ALLOW_REMOTE_SEED=1` **in the deploy
   environment only**; demo login `demo@vaeloom.app / demo1234`
   (override via `DEMO_PASSWORD` in the process environment — the seed does
   not read `.env`, and blank values are rejected). `DEMO_PASSWORD` takes
   effect only when the demo account is created or its legacy non-bcrypt hash
   is repaired; reseeding an existing bcrypt account keeps its password, so
   delete the account or change its password another way first. Restrict or
   remove this account from any non-demo deployment. Seeded memories use
   status `active`, which both the memory list and memory search admit.
7. **Smoke the hero journey** — login → dashboard populated → memory
   search returns the seeded rows → applications kanban loads → resume
   page renders.
   **Screenshot capture procedure** (reproducible via the tracked
   `scripts/capture_screenshots.py`, seeded-demo credentials only): with the
   demo running (`pnpm demo` locally, or this deployment), drive headless
   Chromium (Playwright) at 1440×900. The script captures landing (`/`) in an
   unauthenticated context, then signs in as `demo@vaeloom.app` / `demo1234`
   (override with `DEMO_EMAIL` / `DEMO_PASSWORD`) to capture
   `docs/screenshots/<slug>.png` for: dashboard (`/workspace/<id>`), chat,
   agents, memory, resume, jobs, applications, search (all under
   `/workspace/<id>/…` — the id is discovered from the post-login URL or
   `GET /api/v1/workspaces`), knowledge-graph (Memory page → click the
   "Knowledge Graph" tab), and mobile dashboard. Onboarding (`/onboarding`)
   creates an incomplete onboarding row, so it is captured only with a
   separate throwaway account via `ONBOARDING_EMAIL` / `ONBOARDING_PASSWORD`;
   without those variables the script skips the onboarding captures rather
   than altering the demo account's login state.
8. **Proof link** — put the URL at the top of `README.md` next to the
   case-study link; remove the local-only caveat once live.

## Rollback

One-click redeploy of the previous image. Database: expand/contract
migrations only — the rollback-refusal proof in `pnpm verify:pg` depends
on downgrades being able to fail loudly. Never force a downgrade.

## Verified Showcase Topology (2026-12-29)

```mermaid
flowchart LR
  User["Browser"] -->|"HTTPS (same-origin /api/v1/*)"| Web["Vercel Hobby (apps/web, Node 22.x)"]
  Web -->|"Rewrite via INTERNAL_API_URL"| API["Render Free Docker (apps/api, 1 worker)"]
  API -->|"vaeloom_app · :6543 Tx Pooler (statement_cache_size=0)"| SupaPool[("Supabase PG16 + pgvector")]
  API -.->|"Boot / CLI alembic · postgres · :5432 Session Pooler"| SupaDDL[("Supabase DDL Port :5432")]
  API -->|"RATE_LIMIT_REDIS_URL (rediss://)"| Redis[("Upstash Redis")]
  Infisical["Infisical prod /"] -->|"Secret Sync"| API
  API -->|"Errors & traces"| Sentry["Sentry (vaeloom-api)"]
  Web -->|"Client errors"| SentryWeb["Sentry (vaeloom-web)"]
```

| Layer | Live Setup | Notes |
| --- | --- | --- |
| Web | Vercel Hobby — `https://vaeloom.vercel.app` | Root directory `apps/web`, Node `22.x`; root `.vercelignore` excludes `**/.next-*` and `**/.trigger` (cuts upload from 382 MB → 2.2 MB) |
| API | Render Free (Docker) — `https://vaeloom.onrender.com` | `apps/api/Dockerfile`, `dockerCommand`: `uvicorn api.main:app --workers 1 --host 0.0.0.0 --port 10000 --no-server-header` (no `sh -c` wrapper; default 4 workers OOMs on 512 MB RAM). Spins down after 15 min idle (~30–50s cold start) |
| Database | Supabase PostgreSQL 16 + pgvector (`ap-south-1`) | Least-privilege runtime `vaeloom_app` (`rolbypassrls = false`) on `:6543` (`statement_cache_size=0`); owner DDL via `:5432` |
| Redis | Upstash Redis (`rediss://`) | `RATE_LIMIT_REDIS_URL` required outside `local` |
| Secrets | Infisical `prod /` → Render Secret Sync | `INFISICAL_ENABLED=false` inside the API container; sync pushes env vars directly to Render |
| Observability | Sentry (`vaeloom-api`, `vaeloom-web`) | Verified end-to-end (`VAELOOM-API-1`, `VAELOOM-API-2`, `VAELOOM-WEB-1` — all resolved) |

### Release-Tag Production Deploys (`v*.*.*` GA Tags)

To keep PR merges to `master` safe while batching multi-PR UI/feature work:

- **Vercel (unconnected Hobby org repo + `apps/web/vercel.json`):** Vercel
  Hobby projects cannot connect directly to a GitHub organization repo, so
  `vaeloom.vercel.app` does **not** auto-deploy on `master` merges. Instead,
  `.github/workflows/release.yml` (`deploy-vercel`) runs `vercel deploy --prod`
  via CLI on GA tags using `VERCEL_TOKEN`, `VERCEL_ORG_ID`, and
  `VERCEL_PROJECT_ID` (synced from Infisical `prod /github` → GitHub Actions
  secrets). `apps/web/vercel.json` also sets `git.deploymentEnabled.master =
  false` as a safeguard if Git integration is ever connected later.
- **Render:** set **Settings → Build & Deploy → Auto-Deploy** to **Off** (keep
  `apps/api/**` build filters if ever re-enabled), copy the **Deploy Hook** URL,
  and store it in Infisical `prod /github` as `RENDER_DEPLOY_HOOK_URL` (synced
  to GitHub Actions secrets).
- **GitHub Actions (`.github/workflows/release.yml`):** `deploy-vercel` and
  `deploy-render` fire only on non-prerelease `v*.*.*` tags (skip `*-rc.*` /
  `*-beta.*` and skip cleanly if secrets are unset). Render receives
  `?ref=<GITHUB_SHA>` (or `&ref=<GITHUB_SHA>` when the hook already carries
  `?key=...`) so the exact tagged commit deploys.

### Production Gotchas Learned on First Deploy

- **Same-origin cookie proxy:** leave `NEXT_PUBLIC_API_URL` unset on Vercel and set `INTERNAL_API_URL=https://vaeloom.onrender.com`. `next.config.js` rewrites `/api/v1/*`, `/csrf-token`, and `/health/*` same-origin so `HttpOnly; Secure; SameSite=Lax` cookies work across Vercel and Render. Server routes (`/auth/callback`, public profile SSR, `csrf.ts`) also fall back to `INTERNAL_API_URL` (`6ee58e4b`).
- **`ALLOWED_ORIGINS` format:** must be a JSON array (`["https://vaeloom.vercel.app"]`); `pydantic-settings` rejects comma-separated strings.
- **Render `dockerCommand` quoting:** wrapping commands in `sh -c "..."` exits with status `127` on Render; use the bare `uvicorn` command on port `10000`.
- **Supabase OAuth Redirect URLs:** set Site URL to `https://vaeloom.vercel.app` and add `https://vaeloom.vercel.app/auth/callback` and `https://vaeloom.vercel.app/**` in **Authentication → URL Configuration**; otherwise Supabase falls back to `http://localhost:3000`.
- **Alembic log redaction:** `apps/api/alembic/env.py` redacts credentials via `make_url(db_url).render_as_string(hide_password=True)` (`e83330df`).
- **Render stale deploy recovery & build filters:** If a Render Free manual deploy overlaps a canceled auto-deploy and stalls with a stale container image, trigger **Manual Deploy → Clear build cache & deploy**. Add `apps/api/**` under **Settings → Build Filters → Included paths** so docs/web-only merges do not rebuild the API image.
- **Rotate credentials** if any password or key was ever printed in logs or pasted into chat before updating Infisical `prod /` (auto-sync pushes updated values to Render).

## Explicitly not in this runbook

Kubernetes/Istio/SPIFFE, PgBouncer, read replicas, Kafka, Temporal,
multi-region. Each has a named trigger in `../TODOS.md`; the architecture
review in `showcase-completion-plan.md` explains why each would break a
core invariant if adopted before its trigger fires.
