# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Docs & Mermaid Diagrams (PR #171):** Added 6 Mermaid diagrams across
  `docs/showcase-deploy.md`, `docs/API_REFERENCE.md`,
  `docs/DEVELOPER_ONBOARDING.md`, `docs/DEPLOYMENT_RUNBOOK.md`,
  `docs/DISASTER_RECOVERY.md`, and `docs/ROADMAP.md`, plus 3 missing
  subdirectory indexes (`docs/coding-guidelines/README.md`,
  `docs/developer-experience/README.md`, `docs/frontend/README.md`).
- **Deployment Hygiene Guidelines (PR #170):** Added monorepo build-filter,
  auto-deploy gating, secret-sync batching, and runtime secret rotation rules to
  `AGENTS.md`.

### Changed

- **Legacy Archive & Dependency Cleanup (PR #166, PR #167):** Removed
  `archive/integrations-legacy-ts/` (history preserved in git per ADR-048),
  resolved the remaining 6 Dependabot PRs (`@types/react ^19.3.4`,
  `postcss ^8.5.35`, `@nestjs/core` & `@nestjs/common ^11.1.18`,
  `@nestjs/jwt ^11.0.2`, `pytest 9.2.0`, `pytest-asyncio 1.5.0`, dev-lint,
  dev-test), and fixed the broken archive link in `archive/README.md`. Open
  Dependabot alerts dropped from 37 to 5 (all upstream-unpatched `orjson` ×4 and
  `pillow ImageMath` ×1); `pnpm audit`: 0 advisories.

### Security

- **Critical/High CodeQL Fixes (PR #168):** Hardened `import_from_linkedin`
  SSRF/redirect validation, `get_avatar` / `state.py` / `resume_templates.py`
  path traversal checks, exact hostname checks in `job_board_client.py` and
  `capabilities/page.tsx`, linear-time `HTMLParser` sanitization in
  `sanitize.py`, git argument guards in `packages/vaeloom-sync/src/git.ts`, and
  safe DOM creation in `testing/accessibility/report-template.html`.
- **Docker Runner Image Hardening (PR #169):** Added `apk upgrade --no-cache`
  and stripped `npm`/`npx`/`corepack` from `apps/web/Dockerfile` runner
  (`trivy-docker-web`: 75 → 0 alerts); added `apt-get upgrade -y` and stripped
  `pip`/`uv`/`uvx`/`wheel` from `apps/api/Dockerfile` runner.
- **Remaining CodeQL Fixes & Scan Hygiene (PR #170):** Genericized leaked
  exception details in `admin_console.py`, `agents.py`, `memory.py`, and
  `composio_service.py` (with matching assertions in `test_agents_router.py`);
  replaced flagged regexes with linear scanners across `typstTranspiler.ts`,
  `typst_transpiler.py`, `loop.py`, `capabilities.py`, `executor.py`,
  `skill_catalog_service.py`, and auth `EMAIL_RE`; fixed tainted format string
  in `realtime-client.ts`; removed raw `DEMO_PASSWORD` stdout prints; enabled
  Trivy `ignore-unfixed: true`; and upgraded `github/codeql-action/*` to `@v4`.
  Total open alerts dropped from 935 to 62 (`-873`, 93.4% cleared).

## [0.2.0-rc.2] - 2026-12-30

### Added

- **API Root Status (PR #161):** Added unauthenticated public `GET /` status
  endpoint (`include_in_schema=False`) returning service name, status, version,
  `/health` link, and `web` (when `FRONTEND_URL` is configured) so opening the
  API root no longer returns raw `401 Not authenticated`.

### Fixed

- **Live PostgreSQL `FORCE RLS` Fixes (PR #157):**
  - `VAELOOM-API-3` (`GET /api/v1/auth/me`): first-time Supabase/Google OAuth
    now provisions an isolated personal tenant via
    `tenant_provisioner._create_personal_tenant()` (sets `app.lookup_slug`
    before insert) and reads `Tenant` + `OnboardingState` before `db.commit()`.
  - `VAELOOM-API-5` (`POST /api/v1/auth/signup`): validates
    `PublicUser.model_validate(user)` before `db.commit()` instead of calling
    `db.refresh(user)` after `is_local=true` GUCs clear.
  - `VAELOOM-API-6` (`GET /api/v1/vault-sync/status`):
    `_get_or_create_vault_connector()` now sets `Connector.tenant_id` from the
    workspace owner's `User.tenant_id`.
  - All three Sentry issues verified with 0 new events post-deploy and marked
    resolved.
- **Auth & Cookie Hardening (PR #157, PR #164):** Set `httpOnly: true` and
  `secure: isHttps` on `vaeloom.accessToken` / `vaeloom.refreshToken` in
  `auth/callback/route.ts`, routed `workspace/page.tsx` recovery through
  `/session-expired`, and added bounded unknown-`kid` JWKS refresh (at most one
  forced refresh per 30s cooldown) for PyJWT `2.15.1` key rotation handling.
- **Security Baseline & Docs (PR #157):** Raised `engines.node` to `>=22.24.0`
  in root and `apps/web/package.json` (plus helper scripts/docs) and removed
  placeholder `security@vaeloom.dev` / PGP lines from `SECURITY.md` and
  `docs/SUPPORT.md`.

### Security

- **Node Overrides (PR #162, PR #164):** Bumped `@grpc/grpc-js`
  `1.14.5 → 1.14.6` and `minimatch` (`>=9`) `11.0.10 → 11.0.25` in both
  `package.json` and `pnpm-workspace.yaml` to clear upstream `pnpm audit`
  violations.
- **Python Dependency Security Batch (PR #164):** Consolidated 14 Dependabot
  upgrades (`pillow 13.0.0`, `pyjwt 2.15.1`, `certifi 2026.11.20`, `mcp 2.4.1`,
  `oauthlib 4.0.1`, `dnspython 2.9.2`, OpenTelemetry API/SDK/OTLP `1.46.2` and
  instrumentation/distro/semantic-conventions `0.67b2`, `langgraph 1.3.6`,
  `langgraph-sdk 0.4.17`, `pyasn1 0.6.5`, `urllib3 2.8.1`, `mako 1.4.3`,
  `fastapi 0.168.4`, `starlette 1.11.2`) and bumped
  `lycheeverse/lychee-action@v2.0.2` (kept non-blocking with
  `continue-on-error: true`). Reduced open Dependabot alerts from 120 to 37
  (`apps/api/uv.lock` from 88 to 6; critical alerts from 8 to 1).
  - **Breaking behavior note:** `mcp 2.4.1` refuses cross-origin redirects by
    default to avoid forwarding connector credentials across origins; MCP
    connectors should point directly at their final endpoint URL.

## [0.2.0-rc.1] - 2026-12-29

### Added

- **Deployment:** Live single-region showcase deployed and documented in
  `docs/showcase-deploy.md` and `README.md` (`https://vaeloom.vercel.app` →
  Render Free API → Supabase PostgreSQL 16 + pgvector + Upstash Redis; Infisical
  Secret Sync; Sentry verified end-to-end across `VAELOOM-API-1`,
  `VAELOOM-API-2`, and `VAELOOM-WEB-1` — all resolved)
- **Deploy Hygiene:** Root `.vercelignore` (excludes `**/.next-*`,
  `**/.trigger`, and local artifacts, cutting Vercel uploads from 382 MB to 2.2
  MB) and `.gitignore` entry for `.vercel` (without a blanket `.env*` glob)
- **Database Performance & Indexes (`0081`–`0082`, PR #141):** 82 Alembic
  migrations (head `0082`). Wrapped all 99 bare `current_setting(...)` /
  `auth.<fn>(...)` RLS calls in `(SELECT ...)` InitPlans, consolidated 4
  overlapping permissive policy groups (`marketplace_reviews`,
  `webhook_deliveries`, `workspace_users`, `workspaces`), dropped duplicate
  `ix_loop_checkpoints_workspace_id`, and ensured 19 foreign-key targets are
  covered (18 new B-tree indexes created; `idx_webhook_deliveries_webhook_id`
  already existed from `0058`)
- **Observability:** Conditional, fail-open Sentry error tracking for the API
  and web app — opt-in through `SENTRY_DSN` / `NEXT_PUBLIC_SENTRY_DSN`, PII
  scrubbing, `SENTRY_TRACES_SAMPLE_RATE` (default `0.0`), CSP ingest allowlist,
  and the Next.js `withSentryConfig` import fix (ADR-049)
- **QA:** Full-surface QA evidence under `evidence/qa/2026-12-17-full-surface/`
  — 5,695 backend tests passed, 96 web suites / 1,361 tests, 58 Playwright E2E
  tests, plus repo-wide gates
- **API:** OpenAPI spec (`docs/backend/openapi.yaml`) at v0.2.0 — **352 paths /
  439 operations**
- **Docs:** 49 Architecture Decision Records (`docs/adr/ADR-001` through
  `ADR-049`), root `README.md`, `docs/GLOSSARY.md`, `docs/SUPPORT.md`,
  `docs/ROADMAP.md`, `docs/ARCHITECTURE.md`; historical `00-*` reports bannered,
  duplicate `05-vaeloom-mvp-spec.md` / `vaeloom-mvp-e2e.md` marked superseded
- **Auth/Security:** 139 Row-Level Security policies across `public` (0
  unwrapped InitPlan calls, 0 unindexed foreign keys on live Supabase PG16);
  fail-closed for tenant/user-scoped tables, with 8 accepted unconditional
  `USING (true)` `vaeloom_app` exceptions on scopeless operational tables from
  `0053`/`0054` (tracked in `dr_drill_runner.py` `ACCEPTED_OPEN_TABLES` and
  `docs/security/RLS-SERVICE-POLICY-EXPOSURE.md`); CSRF Redis backend +
  IP-allowlist middleware mounted
- **AI/Agent System:** Resume document pipeline (5 templates, PDF/DOCX compile,
  semantic ATS tools), MCP native integration (`mcp__<Server>__<Tool>` bridge),
  browser scraping tools (SSRF-guarded, per-workspace quota)

### Fixed

- **Security (P0, PR #141):** Removed `vaeloom_app` from
  `p_webhook_deliveries_service` (which granted unconditional
  `FOR ALL USING (true)` alongside `p_webhook_deliveries_tenant`) and scoped
  `p_webhook_deliveries_tenant` to `vaeloom_app`; moved `webhook_deliveries`
  into `APP_ROLE_STRICT_TABLES` in `dr_drill_runner.py`
- **Security:** Redact database passwords in Alembic startup connection logs via
  SQLAlchemy `render_as_string(hide_password=True)` (`e83330df`)
- **Release Pipeline:** Fixed `.github/workflows/release.yml` to build
  `apps/api/Dockerfile` and `apps/web/Dockerfile` with the correct contexts,
  lowercase GHCR image names, and auto-detect prerelease tags (`-alpha`,
  `-beta`, `-rc`) so `v0.2.0-rc.1` publishes as a prerelease with
  `sbom.spdx.json`
- **Web Proxy:** Fall back to `INTERNAL_API_URL` in `/auth/callback`, public
  profile SSR, and server-side CSRF base URL resolution so same-origin Vercel
  proxy deployments reach the backend (`6ee58e4b`)
- **Observability:** Fail-open Sentry setup — a placeholder or malformed DSN
  logs a warning instead of crashing `api.main` import; `next build` loads
  `withSentryConfig` from `@sentry/nextjs/config`
- **API:** Reject synthetic or mock `LLM_API_KEY` values in non-test
  environments so degraded agent paths report honestly; demo seed clears stale
  onboarding state
- **Web:** Redirect stale-cookie sessions to `/session-expired`
- **Deps:** Override `semver` to patched `6.3.2` and `7.8.6` to clear the ReDoS
  audit advisory
- Synced stale doc stats across `README.md`, `docs/showcase-deploy.md`,
  `TODOS.md`, `AGENTS.md`, and `SECURITY.md`
- Fixed case-sensitive doc links (`USAGE-GUIDE.md` → `usage-guide.md`,
  `TEMPLATE.md` → `template.md`); removed stale `(to add)` diagram slots

## [0.2.0] - 2026-08-22

### Added

- **AI/Agent System:** AI service with LLM orchestration, embedding pipelines,
  and RAG support
- **AI/Agent System:** Knowledge Graph service for persistent memory graph with
  community detection
- **AI/Agent System:** Memory Store service with vector and relational hybrid
  storage
- **AI/Agent System:** Agent Engine for autonomous agent execution and tool
  calling
- **AI/Agent System:** Prompt library, evaluation framework, model benchmarking,
  and versioning
- **AI/Agent System:** Semantic ATS scoring, browser scraping tools, resume
  document pipeline
- **AI/Agent System:** Injection classifier for prompt safety
- **AI/Agent System:** MCP (Model Context Protocol) native integration
- **AI/Agent System:** LangGraph durable execution with Temporal integration
- **Auth/Security:** IAM service with role-based access control (RBAC) and
  policy engine
- **Auth/Security:** Auth service supporting OAuth2, OIDC, and SAML 2.0
- **Auth/Security:** API Gateway with JWT-based authentication and rate limiting
- **Auth/Security:** 42/42 Row-Level Security policies (fail-closed)
- **Auth/Security:** CSRF Redis backend, IP allowlist middleware, security
  headers
- **Auth/Security:** DPIA v1.2 All Regions, GDPR 31-table coverage, data
  retention
- **Backend:** Search service with full-text, vector, and hybrid search
- **Backend:** Recommendation service with embedding-similarity weighted scoring
  (distance, importance, recency, usage, optional context-tag boost),
  workspace-scoped preference vectors, and usage-ranked trending
- **Backend:** Event Bus with pub/sub, event sourcing, and stream processing
  (BullMQ)
- **Backend:** Document Ingestion pipeline with OCR, chunking, and indexing
- **Backend:** Notification service with email, push, and webhook delivery
- **Backend:** Billing service with usage metering, invoicing, and payment
  processing
- **Backend:** Connector service for third-party integrations (Slack, Notion,
  Google Drive, etc.)
- **Backend:** Integration service for low-code workflow automation
- **Backend:** Plugin service for hot-loadable extensions
- **Backend:** Job Scheduler for distributed task orchestration (Redis/BullMQ)
- **Backend:** Audit service for immutable audit log with tamper detection
- **Backend:** Analytics service for event collection, aggregation, and
  dashboards
- **Backend:** Circuit breaker, fallback policies, per-agent rate limits
- **Database:** Schema with migrations for PostgreSQL (23+ Alembic migrations)
- **Database:** Vector store with pgvector embeddings
- **Database:** Resume artifacts table, retention runs, tenant workspace
  isolation
- **Frontend:** Next.js 15 web application with 18+ wired pages
- **Frontend:** Resume builder with template picker, live preview, PDF+DOCX
  download
- **Frontend:** Dark/light mode, keyboard shortcuts, responsive design
- **Frontend:** SWR caching, route prefetching, image optimization
- **DevOps:** CI/CD pipelines with GitHub Actions (11 workflows)
- **DevOps:** Docker multi-stage builds (API + Web)
- **DevOps:** Kubernetes manifests (63+ YAML files)
- **DevOps:** Terraform infrastructure modules (12 modules)
- **DevOps:** Prometheus metrics, Grafana dashboards (3 dashboards, 23 panels)
- **DevOps:** SBOM/SLSA L2 supply chain security
- **Monitoring:** OpenTelemetry tracing, structured logging with correlation IDs
- **Monitoring:** 9 alert rules, SLO 99.9%, synthetic health probes
- **Operations:** Incident response runbooks (3 runbooks)
- **Operations:** Rollback strategy, disaster recovery plan
- **Documentation:** 44 Architecture Decision Records (ADR-001 through ADR-044)
- **Documentation:** ~1033 documentation files across 22 categories
- **Documentation:** 66 phase prompts (3 tracks x 22 phases)
- **Documentation:** OpenAPI spec with 162 paths / 203 ops (v0.2.0, regen
  2026-09-15)
- **Testing:** 2731 pytest tests (94% coverage)
- **Testing:** 34 Jest tests, 60 E2E tests (24 gating + 36 visual)
- **Testing:** Smoke test infrastructure
- **Monorepo:** Nx build system with pnpm workspaces
- **Monorepo:** Shared types, ESLint config, and UI Kit packages
- **Monorepo:** TypeScript, Python, and REST API SDKs
- **Infrastructure:** Monolith-with-modules architecture (FastAPI + Next.js)

## [0.1.0] - 2026-07-17

### Added

- Initial MVP monorepo scaffold with Nx build system and pnpm workspaces
- Core package architecture (`packages/`) — shared types, ESLint config, UI Kit
- API Gateway (`apps/api/`) with authentication middleware
- Web application (`apps/web/`) with Next.js frontend
- AI service (`apps/ai-service/`) with LLM integration
- 18 microservices (`services/`) covering the full platform feature set
- Database schema and migration tooling (`database/`)
- Kubernetes deployment configurations (`infra/kubernetes/`)
- Terraform infrastructure-as-code (`infra/terraform/`)
- Docker Compose environment for local development
- GitHub Actions CI/CD workflows
- TypeScript, Python, and REST API SDKs (`sdk/`)
- Documentation framework with architecture overview and API docs
- Security tooling (Dependabot, CodeQL, Semgrep, Trivy)

[unreleased]: https://github.com/Driftloom/Vaeloom/compare/v0.2.0-rc.2...HEAD
[0.2.0-rc.2]:
  https://github.com/Driftloom/Vaeloom/compare/v0.2.0-rc.1...v0.2.0-rc.2
[0.2.0-rc.1]: https://github.com/Driftloom/Vaeloom/releases/tag/v0.2.0-rc.1
[0.2.0]: https://github.com/Driftloom/Vaeloom/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Driftloom/Vaeloom/releases/tag/v0.1.0
