# QA Campaign Plan — Full Surface Test & Debug (2026-12-17)

**Role:** high-level tester + debugger.
**Goal:** exercise every feature that has a test case in this repository, from the
public surface through the authenticated workspace, prove each suite's real
result, and fix the defects the run exposes without weakening assertions.

**Branch:** `main` (working tree carries uncommitted user changes — they are part
of the system under test and must not be reverted).
**Head:** `a9ba8b6a`.

---

## 1. Measured surface (this session)

| Surface | Measured | Source |
| --- | --- | --- |
| Backend test files (`apps/api/tests/**/test_*.py`) | 463 | `git ls-files` |
| Backend test files incl. helpers/fixtures | 476 | `Get-ChildItem` |
| Web unit/component tests (`*.test.ts(x)`) | 78 | `Get-ChildItem` |
| Playwright E2E specs | 12 | `apps/web/e2e/*.spec.ts` |
| Workspace route manifest entries | 47 (`EXPECTED_MIN_COVERAGE = 34`) | `src/lib/route-manifest.ts` |
| Alembic revisions | 80 (head `0080`) | `apps/api/alembic/versions` |

No test counts, coverage figures, or pass rates are asserted in this plan. Every
number in the results file is read from a command run in this session.

---

## 2. Requirement inventory (traceability source of truth)

| ID | Requirement | Priority | Verification |
| --- | --- | --- | --- |
| REQ-QA-01 | Web TypeScript compiles with no errors | P0 | `npx tsc --noEmit` |
| REQ-QA-02 | Web lints clean | P1 | `pnpm lint` (web scope) |
| REQ-QA-03 | All 78 web unit/component suites pass | P0 | `npx jest` |
| REQ-QA-04 | Full backend suite passes serially with hermetic SQLite (partitioned serial bucket runs + isolated/file reruns) | P0 | `pytest @<bucket-manifest> -o addopts=""` (`buckets/A..F`; no single full-suite serial run) |
| REQ-QA-05 | Security, auth, CSRF, RLS and tenant-isolation suites pass with negative controls | P0 | `tests/security/`, `tests/middleware/`, `tests/adversarial/`, `test_auth*`, `test_rls*`, `test_zero_trust*`, `test_data_isolation` |
| REQ-QA-06 | Agent loop, orchestrator, ReAct, graph, temporal, capability suites pass | P0 | agent/orchestrator/graph/temporal/capability test files |
| REQ-QA-07 | Memory, search, knowledge-graph, recommendations, learning suites pass | P0 | memory/search/knowledge/recommend/learning/context files |
| REQ-QA-08 | Documents, module05, files, folders, resumes, versions, storage, sharing suites pass | P0 | document/module05/file/folder/resume/ingest/vault/version/storage/sharing files |
| REQ-QA-09 | Platform routers (workspace, org, billing, IAM, keys, SSO/SAML/MFA/SCIM, notifications, analytics, scheduler, webhooks, plugins, marketplace, integrations, connectors) pass | P0 | platform bucket |
| REQ-QA-10 | Infrastructure (database, migrations, state, outbox, queue, workers, metrics, logging, health, config, idempotency, resilience, rate limit, pagination, OpenAPI, contracts, seeds) passes | P0 | infra bucket |
| REQ-QA-11 | Public E2E: landing, auth, signup/login/logout, password reset, onboarding, profile | P0 | `landing`, `auth`, `onboarding`, `profile` specs |
| REQ-QA-12 | Every workspace route renders (no 404, exactly one `<h1>`) — manifest floor 34 | P0 | `route-smoke.spec.ts` |
| REQ-QA-13 | Feature E2E flows: documents upload, files/chat, memory honesty, mutations, negative paths, quality/axe/overflow | P0 | `module05-documents`, `files-chat`, `memory-honesty`, `mutations`, `negative`, `quality`, `security-identity` specs |
| REQ-QA-14 | Generated artifacts are in sync (design tokens, memory type union, tool fallback, OpenAPI, SDK types) | P1 | `--check` generators |
| REQ-QA-15 | Live-provider suites (MinIO, Ollama Cloud, TypeSafe AI Jev) and deployed-staging suites are explicitly deferred, not silently skipped | P2 | documented in results |
| REQ-QA-16 | Every confirmed defect is fixed and re-verified; no assertion weakened to go green | P0 | per-defect evidence |

---

## 3. Waves

**Wave 0 — Static gates (parallel, background).** REQ-QA-01/02/03/14.
Cheap, fast, independent.

**Wave 1 — Backend area suites (parallel subagents, disjoint file sets).**
REQ-QA-04..10. Each agent owns one bucket, runs it serially
(`-o addopts=""`) with hermetic SQLite env, triages failures to root cause, and
reports exact failing test IDs. Agents do **not** edit shared source; fixes are
applied centrally to avoid write conflicts.

**Wave 2 — E2E stack.** REQ-QA-11..13. Playwright boots the real API
(`api-launcher.py`) and a production `next build`/`next start` on its own
distDir. Run public/auth specs first, then route smoke, then feature flows.

**Wave 3 — Debug & fix.** For each failure: reproduce in smallest scope, find
root cause, fix source (not the assertion), re-run the failing test plus the
neighbouring suite that could regress.

**Wave 4 — Re-verify & report.** Re-run affected buckets + full static gates.
No single 463-file serial full-suite run is performed; REQ-QA-04 is reported
as partitioned serial bucket runs plus isolated/file reruns. Write `results.md`
with exact commands, counts and residual risks.

---

## 4. Environment contract

Every backend run sets all four URLs (AGENTS.md §1 — `.env` is loaded at import
time and `VAELOOM_TARGET_URL` is not neutralized by conftest):

```powershell
$env:DATABASE__URL="sqlite+aiosqlite:///./<run>.db"
$env:DATABASE_URL="sqlite+aiosqlite:///./<run>.db"
$env:DATABASE_MIGRATION__URL="sqlite+aiosqlite:///./<run>.db"
$env:VAELOOM_TARGET_URL="sqlite+aiosqlite:///./<run>.db"
$env:OTEL_SDK_DISABLED="true"
```

Full-suite runs are serial: `-o addopts=""`. xdist on Windows truncates runs and
is not evidence (AGENTS.md "Backend testing").

E2E uses `pnpm --filter @vaeloom/web test:e2e` from the root; the config builds
into `.next-build` so it cannot clobber a dev server.

---

## 5. Constitution / honesty gates

- Assert exact status codes; no `in (...)` escape hatches added.
- No test edited to make a red run green. A fix changes source, or the test is
  proven wrong with evidence and the change is called out explicitly.
- Security findings require a negative control.
- Live-provider suites are not mocked into "passing"; they are deferred.
- Any code change must keep AGENTS.md truthful.

---

## 6. Out of scope

- Deployed/staging/production environments (local only; remote DDL guard stays on).
- Live provider suites requiring external credentials.
- Visual baseline pixel comparison (`test:e2e:visual`) is advisory on Windows;
  functional + axe gates are in scope.
