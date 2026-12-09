# Showcase Deploy Runbook (single region)

Goal: one public URL a profile visitor can open — API + web + managed
Postgres, seeded demo account, nothing else. This repo intentionally ships
no cloud account, secrets, or Terraform state; those stay with the owner.

## Shape

| Piece | Choice | Why |
| --- | --- | --- |
| Region | One (owner's nearest) | RLS/GUC invariants assume one writer; multi-region is deferred (see `TODOS.md`) |
| Postgres | Managed PG 16 with pgvector (RDS/Cloud SQL/Neon-class) | RLS + rollback proof (`pnpm verify:pg`) only mean something on real PG |
| API | Container from `infra/docker/api.Dockerfile` | Existing image build; same artifact locally and deployed |
| Web | Container from `infra/docker/web.Dockerfile` | `output: 'standalone'` is CI/Linux only — build the image in CI, not on Windows |
| Redis | Managed Redis (or omit for demo: in-memory fallback) | Rate limits fail open without it, by design — visible in metrics |
| Object storage | Managed S3-compatible bucket | Document store; MinIO locally |

## Steps

1. **Provision** managed Postgres in one region; note the internal URL.
2. **Secrets** — generate fresh values on the target machine, never copy
   from `.env` files: `JWT_SECRET` and `ENCRYPTION_KEY` (32+ chars),
   `DATABASE__URL`, `REDIS__URL`, `STORAGE_*`. Full key list:
   `.env.production.template`. **Never set `ALLOW_REMOTE_DDL` on a
   workstation** — migrations run from the deploy environment only.
3. **Migrate** — `uv run --project apps/api alembic upgrade head`
   (80 revisions, head `0080`), then smoke: `/health`, `/health/ready`.
4. **Build & run** images (`infra/docker/api.Dockerfile`,
   `infra/docker/web.Dockerfile`) behind the platform's TLS terminator.
   Web `ALLOWED_ORIGINS`/CSP must admit the deployed API origin — outside
   localhost, `connect-src` only admits configured origins
   (`apps/web/src/middleware.ts`); a silent CSP block looks like a dead API.
5. **Seed demo** — run the seed with `ALLOW_REMOTE_SEED=1` **in the deploy
   environment only**; demo login `demo@vaeloom.app / demo1234`
   (override via `DEMO_PASSWORD`). Restrict or remove this account from
   any non-demo deployment.
6. **Smoke the hero journey** — login → dashboard populated → memory
   search returns results → applications kanban loads → resume page
   renders. Regenerate `docs/screenshots/` from this deployment.
7. **Proof link** — put the URL at the top of `README.md` next to the
   case-study link; remove the local-only caveat once live.

## Rollback

One-click redeploy of the previous image. Database: expand/contract
migrations only — the rollback-refusal proof in `pnpm verify:pg` depends
on downgrades being able to fail loudly. Never force a downgrade.

## Explicitly not in this runbook

Kubernetes/Istio/SPIFFE, PgBouncer, read replicas, Kafka, Temporal,
multi-region. Each has a named trigger in `../TODOS.md`; the architecture
review in `showcase-completion-plan.md` explains why each would break a
core invariant if adopted before its trigger fires.
