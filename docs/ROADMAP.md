# Vaeloom Roadmap

> **Last updated:** 2026-12-31 — **Owner:** Product + Platform · Current
> prerelease: **0.2.0-rc.2** (OpenAPI **352 paths / 439 ops** enterprise spec /
> 296 default subset, **49 ADRs**, **82 Alembic migrations**, **139 RLS
> policies**). Live showcase deployed at `https://vaeloom.vercel.app` (Vercel →
> Render Free → Supabase PG16 + Upstash Redis). Phase execution status lives in
> [`specs/phase-contracts/EXECUTION-STATUS.md`](../specs/phase-contracts/EXECUTION-STATUS.md).

## Next: Next Version & Showcase Polish (`v0.2.0` GA)

```mermaid
flowchart LR
  Cur["0.2.0-rc.2 Live (82 migrations, 49 ADRs)"] --> QA["Manual Live QA & Evidence Re-verification"]
  QA --> UI["UI Upgrade & Fresh Screenshots"]
  UI --> GA["v0.2.0 GA + README & Social Preview"]
  GA --> Obs["Observability & SLO-Burn Alerts"]
  Obs --> SOC["SOC 2 Readiness"]
```

- Complete full manual QA pass on `https://vaeloom.vercel.app` (auth/OAuth,
  onboarding, memory search & knowledge graph, resume studio/PDF compile,
  agents, jobs/applications kanban, 0 new Sentry errors).
- Re-verify historical `evidence/phases/ent/ent-p21/` metrics and
  `supervisor.py` / `packages/agent-evals` against current `master` before
  citing figures publicly.
- Land UI upgrade, refresh `docs/screenshots/`, update `README.md` + GitHub
  Social preview, and cut `v0.2.0` (aligning web/SDK/package versions).

## Then: Observability & Reliability

- Add free keep-alive probe against `https://vaeloom.onrender.com/health` (or
  move API off Render Free) to eliminate the ~30–50s cold-start delay.
- Wire Grafana dashboards and alert rules to SLO-burn targets, and enable
  continuous runtime verification beyond `/health/ready`.
- Note: `.github/workflows/release.yml` already ships tagged GHCR images,
  SPDX SBOM, and SLSA build-provenance attestations (`v0.2.0-rc.1`,
  `v0.2.0-rc.2`).

## Then: Mobile & Enterprise Graduation

- Execute `docs/MOBILE_AUDIT.md` findings against
  `docs/frontend/Mobile-Architecture.md` and cover mobile flows in E2E.
- Graduate the 10 enterprise-gated routers behind `enterprise_routes_enabled`
  with per-router live runtime evidence (note: SAML is already wired with
  `signxml` at `apps/api/src/api/routers/auth.py`).

## Then: SOC 2 Readiness

- Freeze control narratives (access, change, backup, incident) against the live
  `0.2.0` implementation (139 RLS policies, audit trail, key rotation, CSRF).
- Close remaining testing gaps (fuzz/chaos/load suites under `testing/`).
- Conduct readiness review and observation window once real customer traffic
  begins.

## Non-Goals (this horizon)

- Rewriting frozen phase evidence (`evidence/phases/`) or SHA-pinned prompts.
- New public API versions (`/api/v2/`) before `v0.2.0` GA lands.
