# Phase 0 — Research (QA campaign)

## Decisions

### D1 — Runner topology
- **Decision:** three runners (Playwright, Jest, pytest) driven from the repo root;
  backend split into area buckets executed by parallel agents.
- **Rationale:** 463 checked-in backend files serial in one process is the only trustworthy
  whole-suite signal on Windows (xdist crashes), but a single serial run gives no
  parallelism. Bucketing preserves serial semantics per bucket while overlapping
  independent buckets.
- **Alternatives:** `-n 4` (rejected: known INTERNALERROR / truncation, AGENTS.md);
  one giant serial run (kept as final confirmation for affected buckets only).

### D2 — Hermetic backend DB
- **Decision:** every pytest invocation exports all four DB URLs to a fresh
  SQLite file plus `OTEL_SDK_DISABLED=true`.
- **Rationale:** `config.py` loads `.env` at import; conftest neutralizes three
  names but not `VAELOOM_TARGET_URL`, and `api/main.py` can run
  `create_all` against the migration engine.
- **Alternatives:** relying on conftest (rejected: documented hole).

### D3 — E2E build mode
- **Decision:** default `build` mode from `playwright.config.ts`, `.next-build`
  distDir, API on 8000 with launcher seeding.
- **Rationale:** exercises the deployed artifact; isolated distDir prevents
  clobbering dev output; launcher resets `e2e.db` per run.
- **Alternatives:** `E2E_WEB_MODE=dev` for speed only if build blocks triage.

### D4 — Fix ownership
- **Decision:** agents diagnose and report; the orchestrator applies source fixes.
- **Rationale:** parallel agents editing the same shared modules would conflict;
  root-cause reports are cheap to merge, patches are not.

## Environment facts (measured this session)

- Working tree has uncommitted changes across API, web, ui-kit, scripts — the
  system under test includes them.
- Backend: 463 checked-in `test_*.py` files; pytest `addopts = -n 4 --dist loadfile
  --timeout=120`.
- Web: 78 unit/component tests; 12 Playwright specs; route manifest 47 ids with a
  documented floor of 34.
- `apps/web/playwright.config.ts` pins `workers: 1`, `fullyParallel: false`,
  API port 8000, web port 3000, retries 0 locally.
- Seed accounts: `audit@vaeloom.test`, `demo@vaeloom.app`,
  `outsider@vaeloom.test`, `onboarding@vaeloom.test` (local/e2e only).
- CSP: production build needs `ALLOW_LOCAL_API=true` for browser→local API; the
  Playwright config already sets it.

## Open questions

None blocking. Visual baselines are advisory (cross-OS rasterization), and
live-provider suites need external services — both recorded as deferred, not
silently skipped.
