# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Deployment:** Live single-region showcase deployed and documented in
  `docs/showcase-deploy.md` and `README.md` (`https://vaeloom.vercel.app` →
  Render Free API → Supabase PostgreSQL 16 + pgvector + Upstash Redis; Infisical
  Secret Sync; Sentry verified end-to-end)
- **Deploy Hygiene:** Root `.vercelignore` (excludes `**/.next-*`,
  `**/.trigger`, and local artifacts, cutting Vercel uploads from 382 MB to 2.2
  MB) and `.gitignore` entry for `.vercel` (without a blanket `.env*` glob)
- **Observability:** Conditional, fail-open Sentry error tracking for the API
  and web app - opt-in through `SENTRY_DSN` / `NEXT_PUBLIC_SENTRY_DSN`, PII
  scrubbing, `SENTRY_TRACES_SAMPLE_RATE` (default `0.0`), CSP ingest allowlist,
  and the Next.js `withSentryConfig` import fix (ADR-049)
- **QA:** Full-surface QA evidence under
  `evidence/qa/2026-12-17-full-surface/` - 5,695 backend tests passed, 96 web
  suites / 1,361 tests, 58 Playwright E2E tests, plus repo-wide gates
- **API:** OpenAPI spec regenerated 2026-09-15 via `scripts/gen_openapi.py` —
  162 paths / 203 ops (was 110 on 2026-08-29)
- **Docs:** ADR-040 (tenant cells control plane) through ADR-044 (zero-trust P1
  hardening) — 44 ADRs total (was 39)
- **Docs:** Root hygiene + governance pass — new root `README.md`,
  `docs/GLOSSARY.md`, `docs/SUPPORT.md`, `docs/ROADMAP.md`,
  `docs/ARCHITECTURE.md`; historical `00-*` reports bannered, duplicate
  `05-vaeloom-mvp-spec.md` / `vaeloom-mvp-e2e.md` marked superseded
- **Auth/Security:** 42/42 Row-Level Security policies confirmed fail-closed (34
  via 0010 + 3 via 0019 + 5 via 0020); CSRF Redis backend + IP-allowlist
  middleware mounted
- **AI/Agent System:** Resume document pipeline (5 templates, PDF/DOCX compile,
  semantic ATS tools), MCP native integration (`mcp__<Server>__<Tool>` bridge),
  browser scraping tools (SSRF-guarded, per-workspace quota)

### Fixed

- **Security:** Redact database passwords in Alembic startup connection logs via
  SQLAlchemy `render_as_string(hide_password=True)` (`e83330df`)
- **Web Proxy:** Fall back to `INTERNAL_API_URL` in `/auth/callback`, public
  profile SSR, and server-side CSRF base URL resolution so same-origin Vercel
  proxy deployments reach the backend (`6ee58e4b`)
- **Observability:** Fail-open Sentry setup - a placeholder or malformed DSN
  logs a warning instead of crashing `api.main` import; `next build` loads
  `withSentryConfig` from `@sentry/nextjs/config`
- **API:** Reject synthetic or mock `LLM_API_KEY` values in non-test
  environments so degraded agent paths report honestly; demo seed clears stale
  onboarding state
- **Web:** Redirect stale-cookie sessions to `/session-expired`
- **Deps:** Override `semver` to patched `6.3.2` and `7.8.6` to clear the ReDoS
  audit advisory
- Corrected stale doc stats (110 paths → 162, 39 ADRs → 44) in `AGENTS.md`,
  `docs/README.md`, `docs/DOCUMENTATION-MAP.md`, `docs/API_REFERENCE.md`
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

[unreleased]: https://github.com/vaeloom/vaeloom/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/vaeloom/vaeloom/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/vaeloom/vaeloom/releases/tag/v0.1.0
