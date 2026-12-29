# Vaeloom

> A memory-first personal intelligence platform for students and early-career
> professionals. Vaeloom ingests the documents, code, and mail you already have,
> turns them into durable structured memory, and runs permission-scoped agents
> over it — a living resume, a career radar, and a workspace that keeps its own
> context.

Vaeloom is a full-stack monorepo: a Next.js 15 App Router frontend, a FastAPI
backend with **352 API paths / 439 operations**, PostgreSQL row-level security
on every table, and an agent runtime with approval gates. This repository is the
working system, not a mockup — every screenshot below was taken from the seeded
demo running locally.

[![CI backend](https://github.com/Driftloom/Vaeloom/actions/workflows/ci-backend.yml/badge.svg)](https://github.com/Driftloom/Vaeloom/actions/workflows/ci-backend.yml)
[![CI frontend](https://github.com/Driftloom/Vaeloom/actions/workflows/ci-frontend.yml/badge.svg)](https://github.com/Driftloom/Vaeloom/actions/workflows/ci-frontend.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/Driftloom/Vaeloom?include_prereleases&label=release)](https://github.com/Driftloom/Vaeloom/releases)

**See it work:** **[Live showcase](https://vaeloom.vercel.app)** _(Render Free
API wakes in ~30–50s after 15 min idle)_ ·
[61-second walkthrough video](docs/screenshots/demo.mp4)
([inline GIF](docs/screenshots/demo.gif)) · `pnpm install && pnpm demo` (all
local, seeded) · [case study](docs/showcase-case-study.md) — problem, hard
problems, limits

![Dashboard](docs/screenshots/dashboard.png)

## What it does

- **Remembers.** Documents are chunked, embedded, and linked into a knowledge
  graph next to relational records. Memory search fuses vector similarity with
  keyword matching (reciprocal-rank fusion; graph traversal is a separate
  knowledge-graph endpoint) — and every read is scoped by tenant, workspace, and
  user.
- **Runs agents.** A ReAct loop dispatches permission-scoped tools with spend,
  token, quota, and tool ceilings. A QA gate validates schema, PII, harm, and
  grounding before an agent result is allowed to reach the user.
- **Maintains a career.** A master resume plus AI-tailored variants, semantic
  ATS scoring, and PDF/DOCX compilation from real templates.
- **Tracks applications.** A kanban board with human-in-the-loop submission
  approvals, so an agent can prepare an application but never send it alone.
- **Is multi-tenant by construction.** `FORCE` row-level security, tenant-bound
  invitations, SSO, and an audit trail. A missing tenant context fails closed.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/memory.png" alt="Memory feed" /></td>
    <td width="50%"><img src="docs/screenshots/knowledge-graph.png" alt="Knowledge graph" /></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/applications.png" alt="Application kanban" /></td>
    <td><img src="docs/screenshots/resume.png" alt="Resume builder" /></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/chat.png" alt="Agent chat" /></td>
    <td><img src="docs/screenshots/search.png" alt="Unified search" /></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/jobs.png" alt="Job search" /></td>
    <td><img src="docs/screenshots/onboarding.png" alt="Onboarding wizard" /></td>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/screenshots/mobile-onboarding.png" alt="Onboarding wizard at mobile width" width="390" style="display:block;margin:auto" /></td>
  </tr>
</table>

![Demo walkthrough — landing, sign-in, dashboard, documents, memory & graph, hybrid search, resume, applications, chat & approvals, developer mode](docs/screenshots/demo.gif)

## Local demo

The demo runs entirely on your machine: SQLite, an in-process mock LLM, no
Redis, no provider keys, no network calls.

**Requirements:** Node 22.22.1+, pnpm, Python 3.12 with
[uv](https://docs.astral.sh/uv/). Run `pnpm demo --doctor` first — it checks
each one and prints the exact fix for anything missing.

```bash
pnpm install
pnpm demo
```

Measured on the dev machine 2026-12-10: `pnpm demo --reset` (fresh seeded
database, dependencies already installed) reached a login-ready demo in
**102.8s** (launch → ready banner; server cold-compile included). Warm restarts
with an existing `demo.db` are faster; a first-ever clone adds `pnpm install` /
`uv` sync time on top of that.

`pnpm demo` seeds `demo.db`, starts the API on `:8000` and the web app on
`:3000`, waits for both to answer, then prints the URL and credentials:

```
Sign in at http://localhost:3000/login with demo@vaeloom.app / demo1234
```

The seed is idempotent and populates every table the UI reads — memories, the
knowledge graph, agents, applications, and a master resume — so the dashboard is
populated on first login, not an empty state. Flags: `--reset` (delete and
re-seed), `--no-seed`, `--api-only`, `--web-only`.

> PDF export uses Playwright Chromium. Install it once with
> `uv run --project apps/api playwright install chromium` if you want to compile
> resumes; everything else works without it.

### Manual setup

```powershell
$env:JWT_SECRET="test-jwt-secret-for-ci-only-32-chars-long!!"
$env:ENCRYPTION_KEY="test-encryption-key-for-local-dev-32b="
$env:DATABASE__URL="sqlite+aiosqlite:///./dev.db"
$env:LLM_API_KEY="mock-key"
$env:OTEL_SDK_DISABLED="true"
uv run --project apps/api python -m uvicorn api.main:app --host 0.0.0.0 --port 8000
```

```bash
pnpm dev:web   # http://localhost:3000 — never bare `pnpm dev`, it is disabled
```

`config.py` calls `load_dotenv()` at import time for the root `.env` and
`apps/api/.env`, so shell variables win only when exported before launch — using
the double-underscore names (`DATABASE__URL`). [AGENTS.md](AGENTS.md) documents
the gotchas that break fresh setups — the CSP `connect-src` allowlist, the
snake_case request / camelCase response asymmetry, and the CSRF auth allowlists.

## Architecture

```mermaid
flowchart LR
  U[Browser] --> W[Next.js 15<br/>App Router]
  W -->|REST + SSE| A[FastAPI]
  A --> O[Agent runtime<br/>ReAct + approval gates]
  A --> M[Memory service<br/>chunk · embed · rank]
  A --> C[Career services<br/>resume · ATS · applications]
  O --> A
  M --> P[(PostgreSQL<br/>FORCE RLS · pgvector)]
  M --> R[(Redis<br/>cache · rate limits)]
  A --> Q[Queue worker<br/>scheduled jobs]
  Q --> P
  A -.->|optional| L[LLM provider]
```

| Layer      | What lives there                                                                                         |
| ---------- | -------------------------------------------------------------------------------------------------------- |
| `apps/web` | 72 App Router routes, design-token driven UI kit, SSE chat, SWR data layer                               |
| `apps/api` | FastAPI modules, orchestrator, memory/career services, 82 Alembic migrations                             |
| `packages` | 9 pnpm packages (`ui-kit`, `shared-types`, `vaeloom-sync`, …) plus a Python `agent-*` stack and `domain` |
| `sdk`      | TypeScript client SDK generated from the OpenAPI contract                                                |
| `plugins`  | Sandboxed example plugins (sentiment, summarizer, translator, tag generator)                             |
| `specs`    | Phase contracts and the API/REST/error standards that govern the implementation                          |
| `docs`     | 500+ Markdown files — architecture, ADRs, security findings, runbooks                                    |
| `archive`  | Legacy TypeScript integrations/connectors, kept for reference (ADR-048)                                  |

## Hard problems

These are the parts worth reading. Each one is a failure mode that a naive
implementation ships, and the invariant that now prevents it.

### 1. Row-level security that fails closed

PostgreSQL RLS is only as good as its context. Vaeloom sets `app.tenant_id`,
`app.workspace_id`, and `app.user_id` as **transaction-scoped** GUCs; a query
issued after the session block reads zero rows and does not raise. Policies put
the workspace group inside parentheses under a top-level `AND`, because SQL
binds `AND` tighter than `OR` and a flat predicate can leave one branch
unconstrained while still looking correct. A migration-time assertion (0066)
fails the chain if any table in `public` lacks RLS or a policy, and the boot
path runs a role guard. Background callers forward an explicit `user_id` into
`scoped_session` — riding the request contextvar is not enough. The remaining
operational tables with service-role grants are documented, with call sites, in
[`docs/security/RLS-SERVICE-POLICY-EXPOSURE.md`](docs/security/RLS-SERVICE-POLICY-EXPOSURE.md).

### 2. The cross-tenant account oracle

An organization member list publishes names and emails. Answering `403` for a
user from another tenant would confirm that the account exists. Vaeloom answers
`404 not_found` — the same response as an unknown id — and binds invitations to
the tenant that issued them: a cross-tenant redeemer gets
`403 invitation_tenant_mismatch`. The workspace-admin fallback in
`check_org_permission` is scoped to the organization's tenant; before that, a
workspace administrator in tenant B could inherit owner authority over an
organization in tenant A.

### 3. SAML assertions cannot be replayed

The SAML verifier checks the signature with `signxml`, validates conditions and
audience, and records the assertion id. A second submission of the same
assertion is rejected with `401 saml_replay_detected` — verified against a live
Keycloak round-trip, not only in unit tests.

### 4. Rate limits that survive a Redis outage

Limits are two-tier and fail **open** on infrastructure failure: a dead Redis
must not take authentication down with it. The limiter distinguishes "over
budget" (deny, with `Retry-After`) from "cannot count" (allow, and record the
degradation), so an outage is visible in metrics instead of becoming an outage
of its own.

### 5. One source of truth for the memory taxonomy

Domain packs define the memory types. The database check constraint was
deliberately dropped (migration 0068) so packs can evolve without a migration;
the service-layer registry is now the only guard on the write path, and **all
four** service write paths validate against it. The TypeScript union is
generated from the Python registry and CI verifies it byte-for-byte, which is
what keeps the two runtimes from drifting.

### 6. An agent result is not trusted until it is checked

The ReAct loop intercepts `act_phase` before static dispatch. Spend, token,
quota, and tool ceilings short-circuit immediately, and a QA verification gate
runs before any result reaches the user. Regression tests prove a rejected act
result never surfaces and that scope and AgentCard gates still deny unauthorised
tools.

![Agent fleet](docs/screenshots/agents.png)

## Verification

Measured from this tree on 2026-12-09, with one exception named here rather than
implied: the Postgres proof is from the last Docker-enabled run. The backend row
is a full serial run of this tree — 8 balanced chunks, no xdist, 2 h 36 m —
excluding only the three `live_provider` tests that require real MinIO, Ollama
and TypeSafe endpoints.

The one backend failure is `test_adv_performance_smoke`, which asserted
`tooled_p50 >= single_p50` over four and six wall-clock samples with no
tolerance. It reproduced on an idle machine in 2 of 8 isolated runs — 875 vs 891
ms, then 250 vs 281 ms — so it was a flaky ordering assertion, not a regression.
It now asserts the deterministic thing the ordering stood in for:
`get_react_stats()["tool_calls_total"] == 4` for the four tooled runs. That pin
passes 8/8 isolated runs, and a control that makes the tooled runs text-only
fails it with `assert 0 == 4`.

| Signal               | Result                                                                                                         |
| -------------------- | -------------------------------------------------------------------------------------------------------------- |
| Backend tests        | 5,658 passed, 90 skipped, 2 xfailed, 1 failed (flaky assertion, since fixed); 3 `live_provider` tests excluded |
| Frontend tests       | 1,354 tests across 95 suites                                                                                   |
| API contract         | OpenAPI 0.2.0 — 352 paths / 439 operations                                                                     |
| Database migrations  | 82 (head `0082`)                                                                                               |
| Postgres proof       | `pnpm verify:pg` — 9/9 checks, including a rollback that must refuse                                           |
| Architecture records | 49 ADRs                                                                                                        |
| Documentation        | 500+ tracked Markdown files under `docs/`                                                                      |

```bash
# backend — serial; the suite is not reliable under xdist on Windows
uv run --project apps/api python -m pytest apps/api/tests/ -q -o addopts=""

# frontend
pnpm --filter @vaeloom/web test
pnpm --filter @vaeloom/web exec tsc --noEmit

# migrations + RLS against a disposable PostgreSQL 16 (requires Docker)
pnpm verify:pg
```

The rollback proof is the interesting one: it plants a memory row whose type
only a temporary pack allows, then requires the downgrade to **refuse** and to
name the constraint and the offending value. A downgrade that cannot fail is not
a test.

## Known limits

- **Pre-fix memory rows are not vector-searchable.** New writes embed centrally
  in `build_memory` (best-effort; EEO demographics are never embedded). Rows
  written before that change carry no `embedding` — 22 of the 25
  `build_memory(...)` call sites historically stored none — and are found by
  keyword/filter search, not vector similarity, until backfilled. This is a
  known gap, not a claim of completeness.
- **Workspace access answers 403 for a cross-tenant caller.** The workspace
  exists and the caller is authenticated, but is not a member or is in another
  tenant, so the answer is 403 rather than 404. A workspace id supplied as a
  query parameter is refused earlier by `TenantMiddleware` with the same 403.
  Both are deliberate: a 404 would conflate "gone" with "not yours".
- **The local demo targets SQLite; the live showcase runs on PostgreSQL.** This
  repository intentionally ships no cloud credentials or Terraform state. The
  single-region showcase deployment lives at
  [https://vaeloom.vercel.app](https://vaeloom.vercel.app) (Vercel web proxy →
  Render Free API → Supabase PostgreSQL 16 + pgvector + Upstash Redis; details
  in [`docs/showcase-deploy.md`](docs/showcase-deploy.md)). The PostgreSQL path
  is also exercised by `pnpm verify:pg` and CI. `ALLOW_REMOTE_DDL` must never be
  set on a workstation.

## Repository map

| Path                    | What                                                                        |
| ----------------------- | --------------------------------------------------------------------------- |
| `apps/web`              | Next.js 15 frontend (`@vaeloom/web`)                                        |
| `apps/api`              | FastAPI backend, Python 3.12, managed with uv                               |
| `packages/ui-kit`       | Shared React components and design tokens                                   |
| `packages/shared-types` | Cross-stack types, including the generated memory union                     |
| `packages/vaeloom-sync` | CRDT/vault synchronisation primitives                                       |
| `sdk/typescript`        | Workspace-internal TypeScript client (`@vaeloom/sdk`, generated wire types) |
| `specs/phase-contracts` | Governing phase contracts — start at `00-master-index.md`                   |
| `docs/adr`              | Architecture decision records, ADR-001 … ADR-049                            |
| `docs/screenshots`      | The screenshots in this README                                              |
| `graphify-out`          | Knowledge graph of the codebase for "who calls this" queries                |

## Documentation

- [Documentation index](docs/README.md) — navigation hub
- [Architecture](docs/ARCHITECTURE.md) — C4/HLD/LLD pointers and ADR index
- [API reference](docs/API_REFERENCE.md) — v0.2.0, 352 paths / 439 operations
- [Agent notes](AGENTS.md) — commands and invariants that break fresh setups
- [Contributing](CONTRIBUTING.md) — uv flow and the `pnpm dev:web`-only rule
- [Security](SECURITY.md) — disclosure policy

## License

MIT — see [LICENSE](LICENSE). Security reports: [SECURITY.md](SECURITY.md).
Showcase notes: [case study](docs/showcase-case-study.md) ·
[completion plan](docs/showcase-completion-plan.md).
