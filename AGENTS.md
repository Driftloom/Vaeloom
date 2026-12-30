# Vaeloom — Agent Notes

Operational instructions for agents working in this repo. Every line here is
something that will break a session, or a fact you cannot infer from filenames.

Repo-specific commands and invariants only. Language standards live in
`docs/engineering/Coding-Standards.md`.

---

## Working Agreements & Documentation Maintenance

Read
[`docs/coding-guidelines/GUIDELINES.md`](docs/coding-guidelines/GUIDELINES.md)
before your first non-trivial change, and
[`docs/coding-guidelines/EXAMPLES.md`](docs/coding-guidelines/EXAMPLES.md) for
worked wrong/right pairs drawn from real incidents here.

The short version:

1. **Think Before Coding** — state assumptions, surface interpretations, ask
   when a change touches a listed trigger.
2. **Simplicity First** — no speculative abstraction, no duplicated validation.
3. **Surgical Changes** — match surrounding style, change only what the request
   traces to, mention dead code rather than deleting it.
4. **Goal-Driven Execution** — fail-before / pass-after tests, verify in the
   smallest scope that exercises the change.
5. **Honesty** — exact assertions, no fabricated numbers, no flattering
   defaults.
6. **Documentation & Artifacts Maintenance** — when modifying schemas, APIs,
   domain packs, tokens, or system behavior:
   - **Regenerate committed artifacts**: Never hand-edit `*.generated.ts` or
     committed OpenAPI specs. Run the corresponding generator scripts.
   - **Update documentation**: If an architectural contract, endpoint, or
     invariant changes, update the relevant document under `docs/` or
     `specs/phase-contracts/` and record decisions in `docs/adr/`.
   - **Keep AGENTS.md truthful**: If a command, path, or invariant documented
     here changes, update this file in the same change.

---

## Quick Commands

Run all commands from the **repository root** unless specified otherwise.

| Action                           | Command                                                                                                                                                                                                                                                       |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Frontend dev                     | `pnpm dev:web` (or `cd apps/web && pnpm next dev -p 3000` / `make dev-web` on Unix)                                                                                                                                                                           |
| API dev                          | `pnpm dev:be` (or `make dev-be` on Unix)                                                                                                                                                                                                                      |
| Background queue worker          | `uv run --project apps/api python -m api.workers.queue_worker` (or `make dev-worker`)                                                                                                                                                                         |
| Install Node dependencies        | `pnpm install`                                                                                                                                                                                                                                                |
| Install Playwright Chromium      | `uv run --project apps/api playwright install chromium` (required for resume PDF builds)                                                                                                                                                                      |
| Backend tests (scoped)           | `uv run --project apps/api python -m pytest apps/api/tests/<path> -q` (or `cd apps/api && uv run python -m pytest <path> -q`)                                                                                                                                 |
| Backend tests (serial, reliable) | `uv run --project apps/api python -m pytest apps/api/tests/ -q -o addopts=""` (or in `apps/api`: `uv run python -m pytest tests/ -q -o addopts=""`)                                                                                                           |
| Backend tests + coverage         | `uv run --project apps/api python -m pytest apps/api/tests/ --cov=api --cov-report=term -q`                                                                                                                                                                   |
| Web tests                        | `cd apps/web && npx jest` (or `pnpm --filter @vaeloom/web test`)                                                                                                                                                                                              |
| Web typecheck                    | `cd apps/web && npx tsc --noEmit`                                                                                                                                                                                                                             |
| Typecheck all                    | `pnpm typecheck`                                                                                                                                                                                                                                              |
| Lint all                         | `pnpm lint`                                                                                                                                                                                                                                                   |
| Regenerate OpenAPI               | `pnpm gen:openapi`                                                                                                                                                                                                                                            |
| Regenerate memory type union     | `python scripts/gen_memory_type_union.py` (`--check` to verify in CI)                                                                                                                                                                                         |
| Regenerate UI design tokens      | `python scripts/gen_tokens.py` (`--check` to verify in CI)                                                                                                                                                                                                    |
| Regenerate tool fallback         | `uv run --project apps/api python scripts/gen_tool_fallback.py` (`--check` verifies the committed manifest)                                                                                                                                                   |
| Verify PG migrations (local)     | `pnpm verify:pg` (or `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run_pg_verification.ps1`)                                                                                                                                                   |
| Prove the memory rollback        | `pnpm verify:pg` proves apply/isolate/rollback against a disposable pg16. Steps 3-6 plant a row whose type only a temporary pack allows and require the downgrade to REFUSE, naming the constraint and the value. A downgrade that cannot fail is not a test. |

> [!WARNING] **Do not run `uv run --project apps/api` inside `apps/api`**:
> `--project apps/api` is relative to the current working directory. If you are
> already inside `apps/api`, omit `--project apps/api`
> (`uv run python -m pytest ...`), or stay in the root.

> [!NOTE] On Windows PowerShell, `make` is not recognized by default. Use the
> direct `pnpm` or `uv` commands listed above.

## CRITICAL: Never use `pnpm dev`

Bare `pnpm dev` is disabled at the root — it echoes an error and exits 1. It
previously ran `nx run-many --target=dev --parallel` across packages and hung.
Use `pnpm dev:web` or `pnpm dev:be`.

---

## Six things that WILL break

### 1. `.env` IS loaded at import time & Remote DDL is Guarded

`model_config = {"env_prefix": "", "case_sensitive": False}` in
`apps/api/src/api/config.py:280` has **no `env_file`** — but that is only half
the story. `config.py:6-21` calls `load_dotenv()` **at import time** for the
root `.env` and `apps/api/.env`, so **a `.env` row IS visible to settings**.
Export the variable in your shell when you need to override one, and note the
double underscore for nested settings: `DATABASE__URL` maps to `database__url`.

**Why this bites the backend suite.** `apps/api/tests/conftest.py:9-11`
neutralizes `DATABASE__URL`, `DATABASE_URL` and `DATABASE_MIGRATION__URL` with
`os.environ.setdefault(...)` — but it does **not** neutralize
`VAELOOM_TARGET_URL`. `api/database.py:82-85` falls back to that variable when
the migration URL is empty, so a `.env` pointing `VAELOOM_TARGET_URL` at a
remote database makes `get_migration_engine()` return a real remote engine and
`api/main.py:131-132` run `Base.metadata.create_all` against it — **outside**
the Alembic remote-DDL guard below. Point all four at sqlite to run
hermetically:

```powershell
$env:DATABASE__URL="sqlite+aiosqlite:///./test_dev.db"
$env:DATABASE_URL="sqlite+aiosqlite:///./test_dev.db"
$env:DATABASE_MIGRATION__URL="sqlite+aiosqlite:///./test_dev.db"
$env:VAELOOM_TARGET_URL="sqlite+aiosqlite:///./test_dev.db"
```

Setting them to `""` does **not** work from PowerShell — `$env:X=""` _removes_
the variable, so `load_dotenv` refills it from `.env`.

**Remote DDL Guard**: `apps/api/alembic/env.py` strictly blocks running
migrations against any non-local/cloud database (e.g. Supabase, AWS RDS) from a
local workstation unless `ALLOW_REMOTE_DDL=1` is explicitly exported. Never
place remote production or staging database URLs in local `.env` files. Cloud
database credentials are restricted to CI/CD secrets and deployment runners.

### 2. CSP blocks browser calls to the local API

`connect-src` in `apps/web/src/middleware.ts:89-115` only admits
`localhost:8000`/`127.0.0.1:8000` when `NODE_ENV === 'development'`, or
`ALLOW_LOCAL_API === 'true'`, or the request hostname is localhost. Outside
that, `fetch` calls to the local API fail **silently** — no console error, no
network row. The CSP lives in `middleware.ts` only, not `next.config.js`.

### 3. Casing differs by direction

Responses are camelCased automatically: `transformKeys`
(`apps/web/src/lib/api.ts:130`) is applied inside `api.request`
(`apps/web/src/lib/api.ts:440`), so anything going through `request()` gets it
for free. `api-client.ts` imports the same function rather than redefining it.

Request parameters do **not** transform — `encodeParams`
(`apps/web/src/lib/api-client.ts:34`) passes keys through, so query strings and
JSON bodies stay snake_case.

Raw `fetch` bypassing `request()` gets no transform at all.

### 4. CSRF and auth allowlists are narrow and must agree

`csrf.SKIP_PREFIXES` in `apps/api/src/api/middleware/csrf.py` is
`frozenset({"/scim"})` — **not** `/api/v1/auth`. That was deliberately narrowed;
a blanket auth skip would exempt every future auth endpoint.

- `csrf.SKIP_PATHS` enumerates individual public endpoints, including
  `/csrf-token` and several `/api/v1/auth/*` paths.
- `auth.PUBLIC_PATHS` (`apps/api/src/api/middleware/auth.py`) is a separate list
  with its own auth entries.
- `/api/v1/auth/refresh` is **conditionally** exempt — skipped only when the
  credential is explicit in the body; a cookie-borne refresh is challenged,
  because rotation makes a forged retry lock the user out.

**A new auth endpoint must be added to both lists** or it returns 403.

### 5. PDF & resume compilation fails without Playwright Chromium

`apps/api/src/api/services/document_builder.py` renders resume PDFs via
Playwright Chromium (`page.pdf()`). If Chromium is not installed, the compile
endpoints (`POST /resumes/{id}/compile`) raise an error and return **HTTP 503**.
Install it once locally using:
`uv run --project apps/api playwright install chromium`.

### 6. Trigger tasks need a service credential, and there is ONE call path

The Trigger.dev tasks in `apps/web/src/trigger/` call the backend as a service.
There is no browser session in a worker, so they present an API key as
`X-API-Key`; the backend resolves it to a user id and tenant
(`apps/api/src/api/middleware/auth.py:84-142`), so the route's own workspace
checks still apply. The key must be `vael_`-prefixed and at least 20 characters.

- The credential comes from `VAELOOM_SERVICE_API_KEY` (`BACKEND_API_KEY` is an
  alias). Without it, a task **refuses to make the request** rather than calling
  unauthenticated and reporting a 401 as a failure.
- The key needs a **write-capable** identity. The routes these tasks call are
  gated on write roles, so a viewer-role key gets a 403.
- `apps/web/src/trigger/service-call.ts` is the **only** place that resolves the
  credential, attaches the header, encodes path segments and parses FastAPI
  error bodies. Every task goes through `callBackend`. A task that hand-rolls
  its own `fetch` can silently omit the key — which is exactly the defect that
  made two tasks report success while doing nothing.
- `apps/web/src/trigger/__tests__/trigger-credential-guard.test.ts` enforces
  that structurally: every task file must import `./service-call` and call
  `callBackend(`, and no task file may contain an `X-API-Key` header literal. A
  new task that bypasses the helper fails that suite.
- The workspace goes in the `X-Workspace-ID` header **only** for routes that
  read it from `request.state.workspace_id` (`get_workspace_id`,
  `apps/api/src/api/dependencies.py:45` — `TenantMiddleware` populates it from
  that header). Routes that take the workspace as a query parameter, or that
  verify it themselves, must not get the header.

---

## Running the servers

```powershell
# Terminal 1 — API. Generate fresh secrets per machine; never reuse.
# JWT_SECRET and ENCRYPTION_KEY must be 32+ chars long.
# In PowerShell on Windows, openssl may not be present; use static dev strings or Python:
$env:JWT_SECRET="test-jwt-secret-for-ci-only-32-chars-long!!"
$env:ENCRYPTION_KEY="test-encryption-key-for-local-dev-32b="
$env:DATABASE__URL="sqlite+aiosqlite:///./dev.db"
$env:LLM_API_KEY="mock-key"; $env:OTEL_SDK_DISABLED="true"
uv run --project apps/api python -m uvicorn api.main:app --host 0.0.0.0 --port 8000

# Terminal 2 — Frontend
pnpm dev:web

# Terminal 3 (optional) — Background queue worker for scheduled/async jobs
uv run --project apps/api python -m api.workers.queue_worker
```

Python is pinned to 3.12 through `apps/api/.python-version` and the venv is
managed by `uv`. Always run commands through `uv run --project apps/api`.

**Port 3000 collisions** — leftover processes block the port. Fix:
`Get-Process -Name "node" | Stop-Process -Force`, then retry.

`apps/web/next.config.js:20` sets `output: 'standalone'` only when
`CI === 'true'` **and** platform isn't win32 — local builds stay fast.

**Test accounts (local/e2e fixtures only — never seeded into a deployed DB)**:

- `audit@vaeloom.test` / `AuditPass123!` (auto-seeded for e2e through
  `apps/web/e2e/api-launcher.py`)
- `demo@vaeloom.app` / `demo1234` (seeded by the demo script and by the e2e
  launcher; in e2e it keeps its own workspace but shares the audit account's
  tenant, because an organization invitation is only redeemable inside the
  inviter's tenant)
- `outsider@vaeloom.test` / `OutsiderPass123!` (e2e only; stays in its own
  tenant, which is what the cross-tenant denial assertions need)
- `onboarding@vaeloom.test` / `OnboardPass123!` (dedicated to the destructive
  onboarding wizard specs, so their resets cannot strand the shared accounts)
- Or sign up locally at `http://localhost:3000/signup`.
- Both seed paths refuse a non-local `DATABASE__URL` unless
  `ALLOW_REMOTE_SEED=1`. Passwords are overridable with `DEMO_PASSWORD` /
  `TEST_PASSWORD` / `ONBOARDING_PASSWORD` / `OUTSIDER_PASSWORD`; emails with
  `DEMO_EMAIL` / `TEST_EMAIL` / `ONBOARDING_EMAIL` / `OUTSIDER_EMAIL`.
- The e2e launcher makes two **local-process-only** overrides, both gated on
  `is_local_database`: it blanks `REDIS_URL` / `REDIS__URL` /
  `RATE_LIMIT_REDIS_URL` (blank, not deleted — `load_dotenv(override=False)`
  refills a deleted variable) so the in-memory backends CI uses are selected,
  and it raises `POST /api/v1/auth/login` from 10/min to 1,000/min because one
  suite run exceeds the brute-force budget and the 429 surfaces as an unrelated
  navigation timeout. Removing either reintroduces a starved event loop or a
  flaky login; `apps/api/tests/test_seed_script_guard.py` pins both.

---

## Backend testing

**Do not trust a full-suite pass/fail count under `-n 4`.** The suite crashes
under xdist on Windows — `INTERNALERROR` plus a fatal exception `0xc000070a`
from the asyncio loop on `tests/security/`. The crash truncates the run, so
reported totals are wrong and a `-n 4` result is not reliable evidence.

- Iterate per-file or per-area.
- Trust `-o addopts=""` (serial) for a whole-suite number.
- `addopts = "-n 4 --dist loadfile --timeout=120 --timeout-method=thread"`
  (`apps/api/pyproject.toml:89`).

**CI worker deaths are self-diagnosing.** The core suite runs with
`CI_INTEGRITY_DIR` and `--ci-watchdog-timeout=240`
(`apps/api/tests/ci_integrity.py`, registered by `apps/api/conftest.py`).

- `worker-gwN.log` — per-worker START/END timeline. A hang dump is written 10 s
  before `--timeout` fires, to a file descriptor, so it survives
  pytest-timeout's `os._exit`. The hanger is the last `START` with no matching
  `END`; its stack follows immediately.
- `CONTROLLER-STALL.log` + exit code **66** — the controller saw no test
  activity for 240 s. `last_started` names the test, and the file carries all
  thread stacks and xdist state. 66 is reserved for this; pytest owns 0–4, so a
  stall can never be misread as a test failure. The watchdog arms at session
  start, so a hung collection is bounded too; do not move it to
  `pytest_collection_finish` (the xdist controller never calls it).
- Artifact `api-ci-evidence` (uploaded `if: always()`) carries both logs plus
  `junit.xml` and `coverage.xml`. The evidence directory is `ci-integrity/`,
  deliberately **not** a dot-directory: `upload-artifact` skips hidden files by
  default, so a `.ci-integrity/` path uploads nothing.
- **Never add `-q` to the core suite.** xdist gates `replacing crashed worker` /
  `maximum crashed workers reached` on `verbose >= 0`, so `-q` hides exactly the
  lines that explain a worker death. `-q` is fine for scoped local runs.
- Keep the watchdog threshold above `--timeout` plus restart overhead, and below
  the job cap minus a normal suite run (240 s vs 180 s, 55-minute cap today).

**Event-loop-bound locks must not live on process singletons.**
`get_state_store()` is process-wide, while pytest-asyncio creates a fresh loop
per test and closes it without cancelling pending tasks. `FileStateStore` keys
its CAS lock by `asyncio.get_running_loop()` (`state_store.py`). Caching one
`asyncio.Lock` on the singleton let a detached checkpoint save abandoned at loop
close hold the lock forever; the next `save_checkpoint` in that worker parked in
`select` with no timer (F-41, run `43400920642`). Do not "optimise" this back to
a single instance lock. Regression tests:
`tests/test_state_store_loop_safety.py`.

Tests use SQLite with a mock backend — a `tmp_path` per-test DB through
`NullPool`. `mock_llm` and `mock_connector_test` are autouse fixtures in
`apps/api/tests/conftest.py:381` and `:436`.

**When patching LLM methods, patch the class _and_ the `llm_service`
singleton.** The class-level fakes take `self`; a bare function assigned to the
singleton does not, and a stale instance attribute left by an earlier test
silently shadows the class patch. See
`apps/api/tests/test_semantic_ats_tools.py`.

Live suites (`apps/api/tests/integration/module05/`,
`apps/api/tests/adversarial/module05/`) use real MinIO S3, real TypeSafe AI Jev,
and real Ollama Cloud. They are marked `live_provider` and bypass the LLM mock.
Run them with `-o addopts=""`.

---

## RLS and multi-tenancy invariants

- **GUCs are transaction-scoped.** `set_config(..., is_local=true)` means a
  query issued _after_ the session block gets zero rows and **does not raise**.
  Any read of a FORCE-RLS table must open its session first and resolve inside
  it. See `apps/api/src/api/services/ranking_weights.py:190-200` for the correct
  shape.
- **`app.user_id` is part of the identity, not just `app.workspace_id`.**
  Policies need a top-level `AND` around the parenthesised workspace group — SQL
  binds `AND` tighter than `OR`, so a flat predicate leaves one branch
  unconstrained while still reading as correct.
- **Riding `TenantContext` is not enough.** The contextvar is populated by
  `TenantMiddleware` on request paths only. A worker, Temporal, or background
  caller with an explicit `user_id` must forward it into
  `scoped_session(..., user_id=user_id)`, or `app.user_id` is unset and it reads
  zero rows.
- **Unset GUCs fail closed.** Don't add a permissive branch for the null case.
- **Every table in `public` needs RLS _and_ a policy.** Migration `0066` ends
  with `_assert_schema_wide_coverage`, which raises if any public table is
  missing either. A migration that creates a table without them fails the chain.
- HNSW indexes already exist (`apps/api/alembic/versions/0011_hnsw_index.py`,
  both `vector_cosine_ops`). The ORM `__table_args__` lists only B-tree indexes
  and is not the complete DB state.
- **An organization membership is a tenant-scoped edge.**
  `OrganizationService.add_member` refuses a `user_id` whose `tenant_id` differs
  from the caller's tenant, and answers `404 not_found` — the _same_ answer it
  gives for an unknown id, because a `403` would be a cross-tenant account
  oracle. The member list publishes every member's name and email, so accepting
  a foreign id was a cross-tenant PII disclosure. An organization invitation is
  bound to a tenant too: a cross-tenant redeemer gets
  `403 invitation_tenant_mismatch`, and the workspace-invitation flow is the
  only adoption path into a tenant. The workspace-admin fallback in
  `check_org_permission` / `require_org_permission` is scoped to the
  organization's tenant — an unscoped `workspace_users` lookup let a workspace
  administrator in tenant B inherit owner authority over an organization in
  tenant A.

---

## Workspace-access invariants

- **There is ONE workspace-access decision.**
  `apps/api/src/api/workspace_access.py::authorize_workspace(db, workspace_id, user_id, *, minimum_role=None, require_ownership=False, tenant_id=None)`.
  Call it; do not re-implement it. The audit (P0-2) consolidated the
  router-local copies of the "may this caller touch this workspace?" predicate
  onto it: **15 router files, 130 call sites**, no local copy left behind. A new
  copy is a regression, and `apps/api/tests/test_workspace_access_parity.py`
  fails the build when one appears — in the router layer _and_ in the service
  and middleware layers (`KNOWN_ROUTER_WORKSPACE_GUARDS` /
  `KNOWN_NON_ROUTER_WORKSPACE_GUARDS`).
- **The denial family is fixed**: 401 unauthenticated, 403 authenticated but not
  permitted (including cross-tenant), 404 the workspace does not exist (or the
  id is not a usable id), 503 the store could not be consulted. There is no 400
  in that family — a malformed workspace id is a 404, because an id that cannot
  name a workspace names no workspace. The helper **raises**; it does not return
  a bool, so a caller cannot invent its own status code.
- **`require_ownership=True` means `workspaces.user_id`,** not "a member whose
  stored role says owner". `routers/applications.py` and
  `routers/capabilities.py` were owner-only and stay owner-only.
- **`minimum_role` is a hierarchy, not a list.** It uses
  `api.roles.has_minimum_role` / `normalize_role`, so a role the vocabulary
  folds onto a tier (`lead` → `editor`) satisfies `"editor"`.
- **The tenant boundary is enforced even when the caller supplies no
  `tenant_id`.** It is derived from the stored rows: the caller's
  `users.tenant_id` and the owner's must agree, so a `workspace_users`
  membership that crosses a tenant boundary confers nothing. Supply `tenant_id=`
  when the request knows it; the explicit check is then applied too.
- **Three things that are deliberately NOT router-local copies.**
  `api.middleware.tenant.check_user_workspace_access` is middleware
  infrastructure — it primes the session's RLS GUCs before it queries, and
  `routers/orchestrator.py` uses it for that reason. And
  `routers/temporal.py::_verify_workflow_workspace_access` is an eighteenth copy
  the audit's inventory missed; it is workflow-scoped (it parses a workspace out
  of a deterministic workflow id and answers 404 "Workflow not found"), so
  folding it into the canonical helper was not authorised. It is listed in
  `KNOWN_ROUTER_WORKSPACE_GUARDS` in the parity suite so the gap stays visible.
  `api.services.agent_service.AgentService._require_workspace_member` is a
  **service-layer** copy the router-only inventory missed too. It raises
  `ValueError` (the route maps it to 404) and answers 404 for both "no such
  workspace" and "not a member", so it still enforces the anti-enumeration rule
  the router helper no longer does. Folding it in would change what the
  agent-run endpoints answer (404 → 403), which was not authorised; it is listed
  in `KNOWN_NON_ROUTER_WORKSPACE_GUARDS` instead.

---

## Memory subsystem invariants

- **Domain packs are the source of truth for the type taxonomy.** `CAREER_TYPES`
  in `apps/api/src/api/services/memory_type_packs.py` is the canonical list. The
  frontend union is generated from it into
  `packages/shared-types/src/types/memory.generated.ts` via
  `python scripts/gen_memory_type_union.py`. CI runs `--check` (byte-exact) in
  `.github/workflows/ci-backend.yml:50`. Never hand-edit `*.generated.ts`;
  `.prettierignore` excludes it so lint-staged cannot reformat the artefact.
- **The whitelist lives in the service, not in Pydantic.**
  `apps/api/src/api/schemas/memory.py:21` defines `MemoryType = str` and
  validates shape only. Migration 0068 **dropped** `ck_memories_type_valid`, so
  the service-layer `memory_type_packs` check is the only guard on the write
  path. Re-adding a Pydantic whitelist recreates the drift.
- **`MemoryTypeRejected` maps to 422**, not 5xx, on create/update/supersede. A
  routine client mistake must not burn the error budget.
- **`supersede_memory` must touch the vector store.** It upserts the successor
  and purges the predecessor. It historically didn't, which made the Corrections
  UI invisible to search — `embeddings` is the primary search path.
- **The vector path must honour caller visibility.** It re-queries `Memory` by
  id, so it needs the same `status_filter`, tenant, workspace, and `source_type`
  filters the caller passed, or `document_chunk` rows consume top-k slots and
  are silently dropped.
- **Retrieval changes belong in `MemoryService.search_memories`**
  (`apps/api/src/api/services/memory_service.py:437`).
  `memory_agent/retrieval.py` is deleted — it had no production importers.
  Ranking and budget logic is `apps/api/src/api/services/context_engine.py`
  (`token_budget=2000`).
- **`user_preference_vectors.preference_vector` is not wired into ranking.**
  `search_ranking.py` consumes structured `preferred_tags` / `preferred_types`;
  the embedding column is read only by `recommendation_service.generate()`.
- **Closed in 0069.** `memory_records` no longer carries its own frozen
  `ck_memory_records_type_valid`, and `import_memories` validates the whole
  batch through the pack registry before writing any of it. The guarantee is now
  **all four service write paths validate**, not three of four.

  The two `document_service` `MemoryRecord(...)` sites validate too. Since 0069
  removed the database constraint, they are the only guard left on
  `memory_records.type`. Both write the constant `"document"`, which is valid,
  so this changes no behaviour today - its purpose is that a future edit to
  either constant cannot slip past the last remaining check. **A third
  `MemoryRecord(` call site added to that module must validate as well.**

---

## Agent loop invariants

- **ReAct is live.** `agent_react_enabled` defaults `True`
  (`apps/api/src/api/config.py:213`). ReAct intercepts `act_phase` before static
  dispatch, so **tests that are about the static ladder must pin
  `settings.agent_react_enabled = False`** — see
  `TestActPhase::test_dispatch_paths` in `apps/api/tests/test_orchestrator.py`.
- **Ceiling short-circuit**: Spending, token, quota, and tool limits terminate
  immediately via the ceiling check in `apps/api/src/api/orchestrator/loop.py`
  (~line 3336 in streaming, ~line 3696 in standard loop).
- **QA Verification Gate**: `run_agent_loop` and the streaming loop each run the
  QA verification gate (`loop.py:3420` and `loop.py:3762`), validating schema,
  PII, harm, and grounding via `QAAgent`.
  `apps/api/tests/test_react_revival_safety.py` proves a rejected act result
  never reaches the user and that scope and AgentCard gates still deny
  unauthorised tools.

---

## Honesty rules

Enforced here, not aspirational.

- Assert the **exact** expected status code.
  `assert res.status_code in (200, 201, 401, 403)` is banned — it passes when
  isolation is broken and auth is broken at once.
- Security tests need **negative controls**: prove cross-tenant access,
  injection payloads, and privilege escalation produce hard denials
  (400/401/403/413).
- **No mocks in live-provider suites.** If the test is in `module05/`, it talks
  to real endpoints.
- **Never fabricate a number.** Do not put a test count, coverage figure, or
  OpenAPI size in this file unless you measured it in this session.
- **Do not edit an expectation to make a test green.** See Known open gaps.

---

## Known open gaps — do not silently "fix" these

- **Golden retrieval `r15` is reconciled (2026-12-09).** The fixture was right:
  cadence words ("weekly", "digest") are no longer anchors in
  `orchestrator/router.py`, so _"generate weekly digest of my job search
  activity"_ routes to `job_search` as expected.
  `tests/eval/test_golden_retrieval.py` passes (2 passed, verified this
  session). The previous "known gap" note described the pre-fix router.
- **Preference learning is workspace-scoped since 0069.**
  `recommendation_feedback` has a nullable `workspace_id` and is deliberately
  NOT backfilled - the parent `recommendations` table has no workspace either,
  so a backfill would be a guess, and a guessed workspace is the contamination
  the column prevents. Learning filters on an exact workspace match, so legacy
  `NULL` rows are quarantined and contribute nothing. `user_preference_vectors`
  is keyed by `(user_id, tenant_id, workspace_id)`; legacy vectors are
  discarded, not migrated. **Every endpoint derives `workspace_id` from
  authenticated context - never from a body.** `POST /feedback` and
  `POST /index` both enforce that the caller is the subject (403 otherwise), and
  `POST /index` takes `workspace_id` from context.
- **Enterprise auth is partial** — SAML 2.0 SP is wired to the router
  (`/saml/metadata`, `/saml/login`, `/saml/callback` in `routers/auth.py`,
  `signxml` verification in `services/saml.py`, replay rejection via
  `services/saml_request_cache.py`). Unprovisioned behavior differs per
  endpoint: `/saml/metadata` still returns SP XML; `/saml/login` answers 503
  without an IdP SSO URL; `/saml/callback` validates the supplied SAML response
  first and then answers 503 without an IdP certificate. RBAC is a
  dependency-injection helper, not middleware.
- **12 tables still carry `USING (true)` service policies** covering
  `vaeloom_app`, and they are **scopeless** — no `tenant_id`, no `workspace_id`,
  no foreign key that could supply one (measured at head 0074; see
  `docs/security/RLS-SERVICE-POLICY-EXPOSURE.md` §7). Migrations 0075–0078
  closed the six **tenant-bearing** tables that had the same unconditional
  grant; those now carry a tenant-scoped policy. The remaining eight operational
  tables have live application call sites, so the app role keeps its access —
  that is an accepted risk, not an oversight. The marketplace pair is public by
  design.
  - `outbox_events` is the one tenant-scoped table with a second branch:
    `current_setting('app.background_relay', true) = 'on'`, set only by
    `database.background_relay_session`. A tenant-scoped policy with no relay
    branch would stall the outbox rather than isolate it.
  - `public.rls_scope_classification` records every table's category, policies
    and call site. `public.rls_scope_backfill_report` records the A5.2 backfill.
    Both are service-role readable.
- **`prometheus-fastapi-instrumentator` is gone.** Metrics are recorded by the
  hand-rolled `MetricsMiddleware` in
  `apps/api/src/api/infrastructure/metrics.py`; do not re-add pfi.

---

## Repo map

Monorepo combining a Next.js 15 frontend workspace (managed with pnpm) and a
FastAPI backend (managed with uv).

### Structure:

```
apps/
  web/                  Next.js 15 App Router frontend (@vaeloom/web)
  api/                  FastAPI backend in Python 3.12 (managed via uv)
packages/
  agent-common/         Shared agent runtime helpers
  agent-contracts/      Agent contract schemas and interfaces
  agent-delegation/     Agent-to-agent delegation primitives
  agent-evals/          Agent evaluation utilities
  agent-memory/         Agent memory abstractions
  agent-observability/  Agent tracing and telemetry helpers
  agent-policy/         Agent policy enforcement helpers
  agent-security/       Agent security guardrails
  agent-skills/         Agent skill loader and definitions
  agent-tools/          Agent tool registry and helpers
  connectors/           Connector shared primitives
  domain/               Shared domain definitions
  eslint-config/        Shared ESLint rules (@vaeloom/eslint-config)
  observability/        OpenTelemetry & tracing helpers (@vaeloom/observability)
  plugin-sdk/           SDK for creating plugins (@vaeloom/plugin-sdk)
  python-common/        Shared Python utilities
  queue/                Queue primitives (@vaeloom/queue)
  service-auth/         Service-level auth helpers (@vaeloom/service-auth)
  shared-types/         Cross-stack TypeScript types & generated unions (@vaeloom/shared-types)
  tsconfig/             Shared TypeScript configs (@vaeloom/tsconfig)
  ui-kit/               Shared React UI components (@vaeloom/ui-kit)
  vaeloom-sync/         CRDT/Vault synchronization primitives (@vaeloom/vault-sync)
archive/
  integrations-legacy-ts/  removed (previously calendar, email, github, google-drive, notion, slack; kept in git history per ADR-048)
  connectors-legacy-ts/    legacy TS packages: graphql, rest (ADR-048)
  connectors-mcp-ts/       legacy TS MCP connector under mcp/ (ADR-036/048)
  agents/                  27 archived root agent scaffold stubs (active agents/career-agent kept at root)
  skills/                  legacy skill transpiler root (claude/codex/qwen mirrors, compiler/, transpiler.py)
sdk/
  typescript/           Public TypeScript client SDK (@vaeloom/sdk)
plugins/
  official/             sentiment, summarizer, translator
  community/            tag-generator, word-count
```

**Where to look**

| Thing                            | Path                                                                                    |
| -------------------------------- | --------------------------------------------------------------------------------------- |
| Phase contracts (governing spec) | `specs/phase-contracts/` — start `00-master-index.md`                                   |
| Execution status                 | `specs/phase-contracts/EXECUTION-STATUS.md`                                             |
| Phase evidence, gates, handoffs  | `evidence/phases/<track>/<track>-pXX/`                                                  |
| Architecture decisions           | `docs/adr/ADR-001…ADR-049`                                                              |
| Coding guidelines                | `docs/coding-guidelines/GUIDELINES.md` & `EXAMPLES.md`                                  |
| Language standards               | `docs/engineering/Coding-Standards.md`                                                  |
| OpenAPI (generated, committed)   | `specs/api/openapi.yaml`, `docs/backend/openapi.yaml`                                   |
| Migrations                       | `apps/api/alembic/versions/` — 82 revisions, head is `0082_fk_and_duplicate_indexes.py` |

A knowledge graph of the codebase lives in `graphify-out/` — useful for "who
calls this" / "what depends on that" before you grep.

---

## Production Deployment Hygiene (Monorepo / Cost-Saving Defaults)

- **Build filters always on:** Scope API hosts (Render/Railway/Fly) to
  `apps/api/**` and frontend hosts (Vercel/Netlify) via an ignored build step
  (`git diff --quiet HEAD^ HEAD -- apps/web/ packages/`). Docs-only merges must
  never trigger app builds.
- **Auto-deploy gating:** Use `After CI Checks Pass` for solo/showcase apps. Use
  release tags (`v*`) or a manual approval gate for production apps with paying
  users.
- **Secret-sync batching:** Disable "auto-redeploy on sync" (Infisical/Doppler)
  during multi-key rotations. Update all secrets in one batch, then
  restart/redeploy once.
- **Build once, deploy many:** For larger teams, build Docker images once in CI,
  push to GHCR/ECR, and pull the prebuilt image in the platform instead of
  rebuilding on every deploy.
- **Runtime secret rotation:** Prefer rolling restarts / runtime reload over
  full Docker image rebuilds when only env vars change.

---

## Known state

Measured numbers are deliberately absent from this file — they go stale. Run the
command and read the output. See
`evidence/phases/mvp/mvp-p00/03-maturity-and-evidence-matrix.md` for the last
full audit and its caveats.
