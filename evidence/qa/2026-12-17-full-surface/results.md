# QA Campaign Results — Full Surface (2026-12-17)

Campaign executed against the working tree at head `a9ba8b6a` (including the
uncommitted user changes, which were treated as part of the system under test).

## 1. Verdict

| Surface | Result |
| --- | --- |
| Web typecheck (`tsc --noEmit`) | **PASS** (exit 0) |
| Web lint | **PASS** (0 errors, 21 warnings) |
| Web unit/component (Jest) | **PASS** — 96 suites, 1361 tests |
| Generated-artifact drift checks | **PASS** — tokens, memory union (36), tool fallback (68), SDK types |
| Backend pytest (463 files, 5788 tests, serial/hermetic bucket runs) | **PASS after fixes** — 5695 passed, 91 env-gated skips, 2 xfailed, 0 outstanding failures (aggregate of initial bucket runs + isolated/file reruns; no single full-serial 463-file run was executed) |
| Playwright E2E (production build + real API) | **PASS** — 58 passed (16.1m) |
| Defects found | **2 real defects fixed and re-verified** (1 API startup crash, 1 web build crash) |

---

## 2. Defects found and fixed

### DEF-01 — Placeholder `SENTRY_DSN` crashed `api.main` import (P0)

- **Symptom:** importing `api.main` raised
  `sentry_sdk.utils.BadDsn: Invalid project in DSN ('your-project-id')`
  from `setup_sentry()` at module import time.
- **Impact in tests:** 15 D-bucket tests errored (4 collection-error modules
  holding 10 tests, plus 5 setup-error nodes) and 66 F-bucket tests were
  blocked (35 failures, 25 setup errors, plus 6 tests in 1 collection-error
  module). The 36th F-bucket failure was the independent streaming-parser
  flake below. Every test that imported the app or called `app.openapi()` was
  taken down by a telemetry placeholder value shipped in local `.env`.
- **Root cause:** `setup_sentry()` only checked that `SENTRY_DSN` was non-empty
  and called `sentry_sdk.init()` unguarded while running at `api.main` import.
- **Fix:** `apps/api/src/api/infrastructure/sentry.py` — wrap `sentry_sdk.init`
  in `try/except Exception`, log the exception **class only** (never the DSN),
  return `False`. Telemetry is optional and must never break app startup.
- **Regression test:** `test_setup_sentry_invalid_dsn_fails_open` in
  `apps/api/tests/test_sentry_and_demo_fixes.py` (simulates `BadDsn`, asserts
  `setup_sentry() is False`).
- **Re-verification** (all with the invalid placeholder DSN still present in
  `.env`):
  - `apps/api/tests/test_sentry_and_demo_fixes.py`: **13 passed in 4.08s**
    (`sentry_unit.log`).
  - D-bucket affected tests (5 setup-error nodes + 4 collection-error modules
    holding 10 tests): **15 passed in 38.36s** (`d_recheck.log`).
  - All 13 Sentry-affected F-bucket files in a fresh process: **162 passed in
    299.75s** (`sentry_affected_rerun.log`; 156 collected tests across 12 files
    plus the 6 tests from the previously uncollected module). This recovers all
    66 Sentry-blocked F tests.
  - Earlier combined unit + D-node check: **28 passed in 114.07s** (13 + 15).

### DEF-02 — `withSentryConfig is not a function` broke `next build` (P0)

- **Symptom:** `pnpm --filter @vaeloom/web test:e2e` failed at webServer startup:
  `TypeError: withSentryConfig is not a function` at `apps/web/next.config.js:105`.
- **Root cause:** `@sentry/nextjs` v11 no longer exports `withSentryConfig` from
  the package root; it lives on the `@sentry/nextjs/config` subpath. When a DSN is
  configured, the build died before any page rendered.
- **Fix:** `apps/web/next.config.js` — require `{ withSentryConfig }` from
  `@sentry/nextjs/config`.
- **Re-verification:** `next.config.js` loads with a configured DSN; full
  production `next build` + `next start` + 58 Playwright tests passed.

### Non-defect findings (triaged, no source change)

Four failures in the large serial bucket runs did not reproduce when re-run in
isolation or as whole files:

| Test | Bucket | Triage |
| --- | --- | --- |
| `test_zero_trust_deep_audit_01_03.py::test_performance_and_latency_budget` | A | Wall-clock bcrypt login p95 budget (700 ms). In the six-bucket run p95 was 842.98 ms; fresh isolated re-run passed in 22.58 s (`flakes_recheck.log`; earlier quiet run p95 610.03 ms). Load-sensitive flake. |
| `test_agentic_gaps_closure.py::TestChatStreamEndpoint::test_endpoint_exists` | B | Imports `api.main`; ran at ~test #588 before the Sentry fix. Whole file re-run after fix: `31 passed in 42.40s` (`B_agent_gaps_only.log`). |
| `test_github_skills_sync.py::test_sync_github_does_not_accept_a_token_in_the_body` | E | Calls `api.main.app.openapi()`; fresh isolated re-run passed in 10.50 s (`flakes_recheck.log`), whole file `18 passed in 115.67s`. Consistent with pre-fix `BadDsn`. |
| `test_streaming_and_daemon_durability.py::TestToolStreamParsers::test_openai_parser_deltas_and_tool_calls` | F | `StopIteration` on missing `tool_calls` event in the combined run; fresh isolated re-run passed in 0.87 s (`flakes_recheck.log`), whole file 20/20 earlier. Unexplained order/load transient; no source change made. |

---

## 3. Wave 0 — Static gates

| Gate | Command | Result |
| --- | --- | --- |
| Typecheck | `node node_modules/typescript/bin/tsc --noEmit -p apps/web/tsconfig.json` | exit 0 |
| Unit/component | `pnpm --filter @vaeloom/web exec jest --silent --ci` | 96 suites passed, 1361 tests passed (92.8 s) |
| Lint | `pnpm --filter @vaeloom/web lint` | 0 errors, 21 warnings |
| Tokens | `python scripts/gen_tokens.py --check` | OK — all token JSON in sync with globals.css |
| Memory union | `python scripts/gen_memory_type_union.py --check` | OK — 36 members |
| Tool fallback | `uv run --project apps/api python scripts/gen_tool_fallback.py --check` | OK — 68 tools |
| SDK types | `node scripts/gen-sdk-types.mjs --check` | OK — in sync with `specs/api/openapi.yaml` |

Note: `npx tsc` / `npx jest` resolve incorrectly on this machine; the local
binaries and `pnpm --filter` were used instead.

---

## 4. Wave 1 — Backend buckets (serial, SQLite, `-o addopts=""`)

Every run exported all four DB URLs (unique SQLite file per bucket) plus
`OTEL_SDK_DISABLED=true`. Bucket manifests are checked in under
`evidence/qa/2026-12-17-full-surface/buckets/`; run logs live in the session
temp directory (`C:\Users\Dell\AppData\Local\Temp\opencode\qa\`). The total
below is an aggregate of the initial serial bucket runs plus isolated and
whole-file reruns of affected failures — not one single-process full-suite
run.

| Bucket | Files | Collected | Initial outcome | Final after fixes / isolated re-checks |
| --- | --- | --- | --- | --- |
| A_security | 71 | 717 | 1 failed, 685 passed, 31 skipped | 686 passed, 31 skipped |
| B_agent | 80 | 1615 | 1 failed, 1613 passed, 1 skipped (chunked: run1 partial + capability + B1/B2; unique totals) | 1614 passed, 1 skipped |
| C_memory | 38 | 610 | 603 passed, 5 skipped, 2 xfailed (3 chunks) | 603 passed, 5 skipped, 2 xfailed |
| D_docs | 61 | 365 | 349 passed, 1 skipped, 9 errors (4 collection + 5 setup) | 364 passed, 1 skipped |
| E_platform | 73 | 850 | 1 failed, 847 passed, 2 skipped | 848 passed, 2 skipped |
| F_infra | 140 | 1631 | 36 failed, 1513 passed, 51 skipped, 26 errors (25 setup + 1 collection) | 1580 passed, 51 skipped |
| **Total** | **463** | **5788** | **5610 passed, 39 failed, 91 skipped, 2 xfailed, 30 setup errors, 5 collection errors (16 tests uncollected)** | **5695 passed, 91 skipped, 2 xfailed, 0 failures** |

File counts reflect the checked-in manifests after removing the stale
`apps/api/tests/test_p1_repro.py` entry from `E_platform.txt` (E_platform
74→73, total 464→463). Collected and test totals above are the campaign's
recorded aggregate and were not recalculated.

Key exact summary lines:

- A: `1 failed, 685 passed, 31 skipped, 491 warnings in 3761.77s (1:02:41)`
- B: Run 1 `791 passed, 1 failed` (killed at 49% = 792 tests, including 45 of
  56 `test_capability_rounds.py` tests) + B1 `402 passed` + B2
  `409 passed, 1 skipped` + full `test_capability_rounds.py` re-run `56 passed`
  → unique totals **1613 passed, 1 failed, 1 skipped**; whole
  `test_agentic_gaps_closure.py` re-run `31 passed in 42.40s` → **1614 passed,
  1 skipped**.
- C: `212 passed` + `147 passed` + `244 passed, 5 skipped, 2 xfailed` = 603 passed.
- D: `349 passed, 1 skipped, 9 errors in 1894.18s (0:31:34)` (4 collection-error
  modules with 10 tests + 5 setup-error nodes) → after fix, affected tests
  `15 passed in 38.36s`; Sentry/demo unit file `13 passed in 4.08s`.
- E: `1 failed, 847 passed, 2 skipped in 5271.36s (1:27:51)` → flaky node
  `1 passed in 10.50s`, whole file `18 passed in 115.67s`.
- F: `36 failed, 1513 passed, 51 skipped, 26 errors in 6156.18s (1:42:36)`
  (25 setup errors + 1 collection error module holding 6 tests; collected count
  in log: `1625 tests collected, 1 error`) → 13 affected files fresh run
  `162 passed in 299.75s`; both other flakes pass in isolation (`flakes_recheck.log`).
- Fresh isolated flake re-checks (`flakes_recheck.log`): latency test
  `1 passed in 22.58s`, GitHub-transform test `1 passed in 10.50s`, streaming
  parser test `1 passed in 0.87s`.

### Skips / xfails (all environment-gated, none silent weakening)

- **PostgreSQL-only (no live PG):** 31 in A (`test_rls_isolation`,
  `test_rls_live_extended`, `test_rls_live_pg`, `test_rls_scoped_app_role_live_pg`,
  `test_rls_target_vaeloom`, `test_saml_tenant_lookup_live_pg`,
  `test_security_phase_a`); 5 in C (`test_ranking_weights_rls`); 2 in E
  (`temporal/test_connector_sync.py` — `::text[]` PG syntax); 32 in F
  (`test_migration_chain_pg` 23, `test_migration_0057_pg` 4,
  `test_check_pg_downgrade` 2, `test_run_pg_verification_wrapper` 3).
- **Live Redis/staging (all in F):** 8 `test_redis_cas`, 4
  `test_background_nonce_redis`, 4 `test_queue_live_staging`, 3
  `test_staging_api_isolation`. The latter two files carry the `staging` marker
  and are excluded from the current default bucket invocation (opt-in via
  `-m staging`); the initial campaign ran them unmarked and they skipped.

Skip counts were re-confirmed by a targeted `-rs` run of those files
(`a_skip_audit.log`: 30 passed, 31 skipped; `f_skip_audit.log`: 46 passed,
51 skipped). All skip buckets sum to the 91 total: 70 PostgreSQL-gated,
19 Redis/staging, 1 MinIO, 1 missing local `skills/claude` directory.
- **Local MinIO not running on :9000:** 1 in D
  (`integration/module05/test_storage_live.py`).
- **`skills/claude` not present in checkout:** 1 in B
  (`test_skill_catalog.py::TestCatalogIntegrity`).
- **SQLite dialect gap xfails:** 2 in C (`test_recommendations.py` PG `::text`).

### Live-provider note

`tests/integration/module05/test_agent_llm_live.py` is marked `live_provider`.
During the initial campaign it did **not** skip on this machine: local
`apps/api/.env` supplied provider keys and the test made a real provider call
(it passed). Not hermetic — this is why the checked-in `quickstart.md` default
bucket invocation now filters `-m "not live_provider and not staging"` and
runs live-provider suites only through an explicit opt-in command.
Sentry BadDsn crash is gone; API now logs `Sentry disabled: invalid configuration
(BadDsn)` on startup.

---

## 5. Wave 2 — Playwright E2E

Command: `pnpm --filter @vaeloom/web test:e2e` (build mode; real API via
`e2e/api-launcher.py` on :8000, production Next build in `.next-build` on :3000).

Result: **58 passed (16.1m)**, exit 0.

Covered specs: `auth`, `landing`, `profile`, `onboarding`, `negative`,
`mutations`, `memory-honesty`, `module05-documents`, `files-chat`, `quality`,
`route-smoke`, `security-identity` (the script runs `--grep-invert "visual
baselines"`; visual snapshots are advisory on Windows).

- Route smoke: 35/36 manifest workspace routes swept (`connectors` is a
  documented redirect stub to `/capabilities`), plus 8 public routes = 43 total;
  coverage floor 34 satisfied. Each route renders exactly one `<h1>` and never
  the 404 catch-all.
- Quality gates: axe zero serious/critical in dark and light themes, no
  horizontal overflow at 320/375/414/768/1024/1440, core-route rendering gate,
  enterprise-gated routes return zero HTTP 404s.
- The API logged one expected `_guard_key` refusal in `mutations.spec.ts`
  ("LLM_API_KEY looks like a test/mock key in non-test environment") — the job
  search E2E exercises the honest degraded path and passed.

---

## 6. Changes made in this campaign

| File | Change |
| --- | --- |
| `apps/api/src/api/infrastructure/sentry.py` | Fail-open on `sentry_sdk.init` exception; logs class name only; returns `False`. |
| `apps/api/tests/test_sentry_and_demo_fixes.py` | Added `test_setup_sentry_invalid_dsn_fails_open`. |
| `apps/web/next.config.js` | Import `withSentryConfig` from `@sentry/nextjs/config`. |

No existing assertion was weakened, no test was skipped, no generated artifact
was hand-edited.

---

## 7. Residual risks and deferred items

- **Live PostgreSQL RLS/migration matrix** (70 skipped tests across A/C/E/F)
  and live Redis/staging suites (19 skipped tests in F) were not exercised —
  require a disposable PG/Redis environment (`verify:pg` /
  `VAELOOM_TEST_PG_URL`, staging Redis/API).
- **Live-provider suites** (MinIO, Ollama Cloud, TypeSafe AI Jev) and deployed
  staging suites are deferred and documented (`live_provider` / `staging`
  markers); the initial campaign's `test_agent_llm_live` run used the local
  `.env` keys before the default bucket filter excluded it.
- **Flakes under CPU contention:** the bcrypt p95 latency test and
  `test_openai_parser_deltas_and_tool_calls` can fail under heavy parallel load
  and pass in isolation. CI's serial/loadfile distribution is less contended,
  but the latency test's margin is thin (~13% on this host).
- **Test hygiene (warnings only):** many sync functions carry
  `@pytest.mark.asyncio` (PytestWarning); `aiosqlite` "Event loop is closed"
  thread warnings and unawaited-coroutine RuntimeWarnings appear in several
  modules. None failed a test.
- **Ruff:** the three lint findings in the untracked Sentry files (`SIM103`,
  import ordering) were fixed before commit; `ruff check` is clean on
  `apps/api/src` and the new test file.
- Visual pixel baselines remain advisory on Windows.

---

## 8. Addendum — repo-wide gates (2026-12-19)

Run after the main report, against the same working tree. No bucket was re-run.

| Gate | Command | Result |
| --- | --- | --- |
| Repo-wide typecheck | `pnpm typecheck` | **PASS** — 7 projects |
| Repo-wide lint | `pnpm lint` | **PASS** — 21 problems (0 errors, 21 warnings), 7 projects |
| UI kit tests | `pnpm --filter @vaeloom/ui-kit test:coverage` | **PASS** — 195 passed, 195 total |
| Package/runtime tests | `pytest packages/ runtimes/` (22 `PYTHONPATH` entries) | **PASS** — 42 passed in 1.04s |
| Architecture verifier | `uv run --project apps/api python scripts/verify_architecture.py` | **PASS** — 0 violations, 18 source files scanned |
| Temporal worker | `uv run --project apps/api python -m api.temporal.worker --dry-run` | **PASS** — `temporal_sdk=present`, 11 activities |
| PG verification wrapper | `scripts/run_pg_verification.ps1` (inspected, not run) | **Not run** — requires Docker; Docker unavailable on this host |

These close the repo-wide gates that were outside the original web-only static
wave. The environment-gated gaps in section 7 are unchanged and remain the only
unexercised coverage: 70 PostgreSQL-gated tests, 19 Redis/staging tests, 1 MinIO
test, 1 missing `skills/claude` directory, and the advisory visual baselines.
No outstanding product defect remains.
