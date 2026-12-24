# Bundled Skill Installation & Catalog-Inheritance Upgrade Implementation Plan

> **Status:** Draft for user review · **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enable unedited pre-PR #122 workspace installs across all `28` bundled skills and all new bundled installs from PR #122 onward to inherit live `SKILL_CATALOG` updates automatically now and across future catalog changes while preserving every workspace-authored edit verbatim.

**Architecture:** Centralize catalog-vs-workspace document resolution (`resolve_skill_markdown`) and write normalization (`normalize_bundled_skill_config`) in `skill_catalog_service.py`, backed by `LEGACY_BUNDLED_DOC_SHA256S` recording all `41` normalized SHA-256 digests across all `28` bundled skills (`origin/master` `SKILL_CATALOG` commits, web `SEED_CAPABILITIES` fallback documents including `60ce5d3e...` for `resume-optimization`, and the PR #122 catalog baseline digests). Wire the shared resolver uniformly across `skill_injection._resolve`, `routers/capabilities.py`, and `routers/agents.py`, omit `config["markdown_doc"]` on new bundled writes via `useSkillActions.install()` and `normalize_bundled_skill_config()` so future installs inherit dynamically without digest maintenance (while future catalog PRs retain superseded digests in `LEGACY_BUNDLED_DOC_SHA256S` when modifying bundled `SKILL_CATALOG` text if raw or bypassed DB rows exist).

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Async, Pydantic, Next.js / React 19 / TypeScript, Jest, Pytest, `ruff`.

**Spec:** [2026-12-07-skill-install-upgrade-design.md](../specs/2026-12-07-skill-install-upgrade-design.md)

```mermaid
flowchart LR
    T1["Task 1: Catalog hashes & helpers"] --> T2["Task 2: Wire read seams"]
    T1 --> T3["Task 3: Normalize POST/PATCH writes"]
    T2 --> T4["Task 4: Align web install flow"]
    T3 --> T4
    T4 --> T5["Task 5: Full cross-repo & lint verification"]
```

## Global Constraints

- Zero Alembic migrations (`0071+` collides with local `master` migrations `0071`–`0078`); legacy DB rows remain untouched and resolve cleanly on read.
- Preserve every workspace-authored customization verbatim (`source = "workspace"`, `trust_class = "community"`), including explicit `config["trust_class"]` overrides.
- Unchanged legacy or current bundled copies resolve as inherited catalog skills (`source = "catalog"`, `trust_class = "core_trusted"`).
- Keep `SKILL_CATALOG` at `28` bundled entries matching `Driftloom/vaeloom-skills` cross-repo fidelity (`0` failures).
- Keep `/schedule` contrast fixes and `pnpm audit` dependency changes out of scope.

## Review Focus

- **Malformed or non-dict `config` payloads (`None`, non-string `markdown_doc`, whitespace-only):** `resolve_skill_markdown` and `normalize_bundled_skill_config` must handle these without raising `AttributeError` or `TypeError` (pinned in Task 1).
- **Windows `\r\n` / whitespace serialization differences in existing DB rows:** `\r\n` or `\r` line endings stored alongside legacy text must still match `LEGACY_BUNDLED_DOC_SHA256S` cleanly (pinned in Task 1 and Task 2).
- **Single-character workspace edits to legacy or updated bundled skills:** Any customization must stay preserved verbatim (`trust_class = "community"`, `source = "workspace"`) instead of being silently overwritten (pinned in Task 1, Task 2, and Task 3).
- **Non-markdown `PATCH /capabilities/{id}` calls (`enabled`, `autonomy`, `required_scope`):** Partial updates that omit `"markdown_doc"` must leave existing custom `config["markdown_doc"]` untouched (pinned in Task 3).
- **Non-bundled local skill installs in the web UI (`bundled: false`):** Must still persist `config["markdown_doc"]` (and never drop to `doc`) while `bundled: true` catalog installs omit `markdown_doc` (pinned in Task 4).

---

### Task 1: Shared Historical-Hash Registry, Resolver, and Normalizer

**Files:**
- Change: `apps/api/src/api/services/skill_catalog_service.py:1173-1448`
- Test: `apps/api/tests/test_skill_catalog.py:263-290`

**Interfaces:**
- Consumes: `get_catalog_entry(slug: str) -> SkillCatalogEntry | None` (`apps/api/src/api/services/skill_catalog_service.py:1173`)
- Produces:
  - `LEGACY_BUNDLED_DOC_SHA256S: dict[str, frozenset[str]]`
  - `resolve_skill_markdown(name: str, config: dict[str, Any] | None) -> tuple[str, bool]`
  - `normalize_bundled_skill_config(name: str, config: dict[str, Any] | None) -> dict[str, Any]`

- [ ] **Step 1: Write failing unit tests in `apps/api/tests/test_skill_catalog.py` under `TestCatalogIntegrity`**
  - Add `test_resolve_skill_markdown_handles_legacy_edits_and_malformed_configs`:
    - Assert each historical SHA-256 (`resume-quantifier`: `930cfeee844fa36e1e274d99be85205add51832f848188dc14f7d6fb76d1710a`, `resume-bullet-writer`: `345e8271d169bc6455787a6434a88ca0833ffc0a13b8d31d475860be3750bf4e`, `resume-optimization`: `d1bf70e50794a9e85b81b0e08b9c7866497970fa2f94f5a06c726cce6af76abe`) resolves to `get_catalog_entry(slug).markdown_doc` with `is_workspace_authored == False` (`including a CRLF/padded test fixture`).
    - Assert exact current `catalog.markdown_doc` resolves to `(catalog.markdown_doc, False)`.
    - Assert a 1-character customization (`f"{entry.markdown_doc}\nCustom rule."`) returns `(custom_doc, True)`.
    - Assert `config=None`, `config={"markdown_doc": 123}`, and `config={"markdown_doc": "   "}` do not raise and return `(entry.markdown_doc, False)` for a catalog slug and `("", False)` for an unknown slug.
    - Assert `normalize_bundled_skill_config` drops `"markdown_doc"` when matching current or legacy catalog digests (`and whitespace-only`) while keeping `"required_scope"`, `"tags"`, `"autonomy"`, and any custom `"markdown_doc"`.

- [ ] **Step 2: Run test to verify it fails**
  - Run: `$env:PYTHONPATH="apps/api/src"; C:\PROJECTS\PIOS\ClonU\Driftloom\Vaeloom\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skill_catalog.py -k "test_resolve_skill_markdown_handles_legacy_edits_and_malformed_configs" -v`
  - Expected: `FAIL` with `ImportError` (`resolve_skill_markdown` not defined).

- [ ] **Step 3: Implement hash helpers and exports in `apps/api/src/api/services/skill_catalog_service.py`**
  - Add `import hashlib` at top of `skill_catalog_service.py`.
  - Add `_normalize_skill_doc_sha256(doc: str) -> str` (`doc.replace("\r\n", "\n").replace("\r", "\n").strip()` -> lowercase SHA-256 hex digest).
  - Add `LEGACY_BUNDLED_DOC_SHA256S: dict[str, frozenset[str]]` pinning the three exact historical digests from the spec.
  - Implement `resolve_skill_markdown(name: str, config: dict[str, Any] | None) -> tuple[str, bool]` and `normalize_bundled_skill_config(name: str, config: dict[str, Any] | None) -> dict[str, Any]`.

- [ ] **Step 4: Run test to verify it passes**
  - Run: `$env:PYTHONPATH="apps/api/src"; C:\PROJECTS\PIOS\ClonU\Driftloom\Vaeloom\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skill_catalog.py -k "TestCatalogIntegrity" -v`
  - Expected: `PASS` (`0` failures in `TestCatalogIntegrity`).

- [ ] **Step 5: Commit**
  - `git add apps/api/src/api/services/skill_catalog_service.py apps/api/tests/test_skill_catalog.py`
  - `git commit -m "feat(skills): add historical catalog hash resolution and config normalization helpers"`

---

### Task 2: Wire Shared Catalog Inheritance Across All Runtime and API Read Seams

**Files:**
- Change: `apps/api/src/api/services/skill_injection.py:415-452`
- Change: `apps/api/src/api/routers/capabilities.py:364-399` and `1954-2013`
- Change: `apps/api/src/api/routers/agents.py:351-376`
- Test: `apps/api/tests/test_skill_injection.py:208-235` and `apps/api/tests/test_skill_catalog.py`

**Interfaces:**
- Consumes: `resolve_skill_markdown(name: str, config: dict[str, Any] | None) -> tuple[str, bool]` (`skill_catalog_service.py`)
- Produces: Unified `EnabledSkill`, `SkillListItem`, `/capabilities/{id}/test`, and `/agents/capabilities/test` resolution behavior across all catalog and workspace skills.

- [ ] **Step 1: Write failing integration tests for legacy installs and edit preservation**
  - In `apps/api/tests/test_skill_injection.py`:
    - Add `test_legacy_bundled_install_resolves_to_updated_catalog_and_core_trusted` using a constant holding the exact `origin/master` `resume-quantifier` `markdown_doc` string (verified SHA-256 `930cfeee844fa36e1e274d99be85205add51832f848188dc14f7d6fb76d1710a`) with `\r\n` line endings, and assert `enabled_skills()` returns live updated `catalog.markdown_doc`, `source == "catalog"`, and `trust_class == "core_trusted"`.
    - Add `test_customized_legacy_bundled_install_preserves_workspace_edit` (appends one custom line to the legacy doc) and assert `source == "workspace"`, `trust_class == "community"`, and custom text preserved.
  - In `apps/api/tests/test_skill_catalog.py`:
    - Add HTTP-level test verifying a workspace DB row seeded with the legacy `resume-bullet-writer` `markdown_doc` returns live catalog guidance and `trust_class == "core_trusted"` from `GET /api/v1/capabilities?category=skill&include_catalog=true`, passes live `POST /api/v1/capabilities/{id}/test`, and validates live text on `POST /api/v1/agents/capabilities/test`, while a 1-character customized row retains `trust_class == "community"` and its edited text.

- [ ] **Step 2: Run tests to verify they fail**
  - Run: `$env:PYTHONPATH="apps/api/src"; C:\PROJECTS\PIOS\ClonU\Driftloom\Vaeloom\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skill_injection.py -k "legacy_bundled_install" -v`
  - Expected: `FAIL` (legacy DB copy overrides `catalog.markdown_doc` and reports `source == "workspace"` / `trust_class == "community"`).

- [ ] **Step 3: Wire `resolve_skill_markdown` into all four backend read seams**
  - Update `apps/api/src/api/services/skill_injection.py` `_resolve()` (`#L415-L452`) to unpack `(markdown_doc, is_workspace_authored) = resolve_skill_markdown(row.name, config)` and derive `trust_class` and `source` from `is_workspace_authored`.
  - Update `apps/api/src/api/routers/capabilities.py`:
    - Update `_effective_trust_class(config: dict[str, Any], catalog, *, is_workspace_authored: bool | None = None) -> str | None` so when `is_workspace_authored` is omitted it calls `resolve_skill_markdown(catalog.slug, config)` if `catalog` exists, ensuring unedited bundled installs with or without stored legacy docs report `catalog.trust_class` while preserving explicit `config["trust_class"]` and custom workspace docs.
    - `_to_list_item()` (`#L383-L399`) and `test_capability()` (`#L1954-L2013`) to call `resolve_skill_markdown(c.name / cap.name, config)`.
  - Update `apps/api/src/api/routers/agents.py` `test_capability()` (`#L353-L374`) to resolve `markdown_doc, _ = resolve_skill_markdown(cap_name, config)`.

- [ ] **Step 4: Run tests to verify they pass**
  - Run: `$env:PYTHONPATH="apps/api/src"; C:\PROJECTS\PIOS\ClonU\Driftloom\Vaeloom\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skill_injection.py apps/api/tests/test_skill_catalog.py -q`
  - Expected: `PASS` (`0` failures).

- [ ] **Step 5: Commit**
  - `git add apps/api/src/api/services/skill_injection.py apps/api/src/api/routers/capabilities.py apps/api/src/api/routers/agents.py apps/api/tests/test_skill_injection.py apps/api/tests/test_skill_catalog.py`
  - `git commit -m "fix(skills): resolve unchanged bundled catalog copies dynamically across read paths"`

---

### Task 3: Normalize Skill `POST` and `PATCH` Payloads on the Backend

**Files:**
- Change: `apps/api/src/api/routers/capabilities.py:1388-1405` and `1668-1673`
- Test: `apps/api/tests/test_skill_catalog.py`

**Interfaces:**
- Consumes: `normalize_bundled_skill_config(name: str, config: dict[str, Any] | None) -> dict[str, Any]` (`skill_catalog_service.py`)
- Produces: Bundled skill `POST /api/v1/capabilities` and `PATCH /api/v1/capabilities/{id}` persistence without frozen redundant catalog text, while keeping custom edits and unrelated patch fields intact.

- [ ] **Step 1: Write failing API tests for `POST` and `PATCH` bundled normalization**
  - In `apps/api/tests/test_skill_catalog.py`:
    - `test_create_bundled_skill_omits_redundant_catalog_markdown_from_stored_config`: `POST /api/v1/capabilities` for `resume-quantifier` passing exact `catalog.markdown_doc` (and another workspace passing legacy `resume-optimization` doc) returns `201`; inspect persisted DB row `WorkspaceCapability.config` and assert `"markdown_doc" not in cap.config`, while `GET /api/v1/capabilities?category=skill&include_catalog=true` returns live `catalog.markdown_doc` and `trust_class == "core_trusted"`.
    - `test_patch_bundled_skill_preserves_custom_edit_and_unrelated_patches`: `PATCH /api/v1/capabilities/{id}` with a customized `markdown_doc` stores `"markdown_doc"` verbatim; toggling `enabled: False` or patching `autonomy` leaves the custom `"markdown_doc"` intact; `PATCH`ing `markdown_doc` back to exact `catalog.markdown_doc` drops redundant `"markdown_doc"` so it inherits future catalog updates cleanly.

- [ ] **Step 2: Run tests to verify they fail**
  - Run: `$env:PYTHONPATH="apps/api/src"; C:\PROJECTS\PIOS\ClonU\Driftloom\Vaeloom\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skill_catalog.py -k "omits_redundant_catalog_markdown or preserves_custom_edit_and_unrelated_patches" -v`
  - Expected: `FAIL` (`"markdown_doc"` still persisted in `cap.config`).

- [ ] **Step 3: Apply `normalize_bundled_skill_config` in `create_capability` and `update_capability`**
  - In `apps/api/src/api/routers/capabilities.py` `create_capability`: after `_validate_config_claims(category, payload.config)`, normalize `config_to_store = normalize_bundled_skill_config(name, payload.config) if category == "skill" else payload.config` and assign `config=config_to_store`.
  - In `update_capability`: when `cap.category == "skill"` and `"markdown_doc" in config_patch`, run `merged_cfg = normalize_bundled_skill_config(cap.name, merged_cfg)` before assigning `cap.config = merged_cfg`. When `"markdown_doc" not in config_patch`, leave existing `cap.config["markdown_doc"]` untouched.

- [ ] **Step 4: Run tests to verify they pass**
  - Run: `$env:PYTHONPATH="apps/api/src"; C:\PROJECTS\PIOS\ClonU\Driftloom\Vaeloom\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skill_catalog.py -q`
  - Expected: `PASS` (`0` failures).

- [ ] **Step 5: Commit**
  - `git add apps/api/src/api/routers/capabilities.py apps/api/tests/test_skill_catalog.py`
  - `git commit -m "fix(skills): strip redundant bundled markdown_doc on skill create and reset patch"`

---

### Task 4: Align Web Skill Install Flow & Frontend Tests

**Files:**
- Change: `apps/web/src/components/capabilities/skills/useSkillActions.ts:84-110`
- Change: `apps/web/src/app/workspace/[workspaceId]/capabilities/page.spec.tsx:1037-1064`

**Interfaces:**
- Consumes: `SkillRow.bundled` (`apps/web/src/components/capabilities/skills/skill-row-helpers.ts:105`) and `POST /api/v1/capabilities` contract from Task 3.
- Produces: Clean catalog-inheriting `install()` for `bundled` skills while retaining `markdown_doc` writes for unbundled local installs and `saveDoc()`.

- [ ] **Step 1: Update `apps/web/src/app/workspace/[workspaceId]/capabilities/page.spec.tsx` tests first**
  - Update the `#L1037` test (`bundled: true` catalog install) to assert `(config['markdown_doc']).toBeUndefined()` and `expect(config['doc']).toBeUndefined()`, proving catalog-backed installs do not pin stale copies.
  - Add a companion test using `bundled: false` (`installed: false`, unbundled/local seed skill) asserting `config['markdown_doc']` IS populated with `markdownDoc` and `config['doc']` stays `undefined`.

- [ ] **Step 2: Run Jest spec to verify the bundled test fails before updating `useSkillActions.ts`**
  - Run Jest on `apps/web/src/app/workspace/[workspaceId]/capabilities/page.spec.tsx` (linking shared `node_modules` read-only in worktree if absent).
  - Expected: `FAIL` on the `bundled: true` assertion because `useSkillActions.ts` still copies `markdown_doc`.

- [ ] **Step 3: Update `install()` in `apps/web/src/components/capabilities/skills/useSkillActions.ts`**
  - Include `...(!row.bundled && row.item.markdownDoc ? { markdown_doc: row.item.markdownDoc } : {})` inside `capabilitiesApi.create({ config: { ... } })`, updating the inline comment to document catalog inheritance for `bundled` skills and `saveDoc()` for edits.

- [ ] **Step 4: Run frontend tests and checks to verify pass**
  - Run Jest on `apps/web/src/app/workspace/[workspaceId]/capabilities/page.spec.tsx`, `pnpm --filter @vaeloom/web typecheck`, and `pnpm --filter @vaeloom/web lint`.
  - Expected: `PASS` (`0` errors).

- [ ] **Step 5: Commit**
  - `git add apps/web/src/components/capabilities/skills/useSkillActions.ts apps/web/src/app/workspace/[workspaceId]/capabilities/page.spec.tsx`
  - `git commit -m "fix(web): omit bundled markdown_doc during catalog skill installation"`

---

### Task 5: Full Multi-Repo Verification, Docs Validation, and PR Update

**Files:**
- Change (if needed from review): none expected; verify git status clean.

- [ ] **Step 1: Run full Vaeloom backend skill test suite and Python checks**
  - Run: `$env:PYTHONPATH="apps/api/src"; C:\PROJECTS\PIOS\ClonU\Driftloom\Vaeloom\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skill_catalog.py apps/api/tests/test_skill_injection.py apps/api/tests/test_skill_prompt_layer.py apps/api/tests/test_skill_capacity_selection.py apps/api/tests/test_skill_trigger_matching.py apps/api/tests/test_github_skills_sync.py -q`
  - Run: `ruff check` on `apps/api/src/api/services/skill_catalog_service.py apps/api/src/api/services/skill_injection.py apps/api/src/api/routers/capabilities.py apps/api/src/api/routers/agents.py apps/api/tests/test_skill_catalog.py apps/api/tests/test_skill_injection.py`
  - Run: `python scripts/docs_ci_validate.py --check cross-references`

- [ ] **Step 2: Run `vaeloom-skills` cross-repo verification suite against Vaeloom worktree catalog**
  - Run in `C:\PROJECTS\PIOS\ClonU\Driftloom\vaeloom-skills`: `python scripts/verify_all.py --catalog C:\Users\Dell\AppData\Local\Temp\opencode\vaeloom-sync-resume-skills\apps\api\src\api\services\skill_catalog_service.py`
  - Expected: `RESULT: PASS` (`0` catalog/contract/fidelity failures).

- [ ] **Step 3: Push updated branch and post summary on `Driftloom/Vaeloom` PR #122**
  - `git -c http.sslBackend=openssl push origin fix/sync-resume-skill-directives`
  - Post one summary comment on PR #122 explaining the catalog-inheritance & historical-hash resolution upgrade, and watch CI checks (`Python Lint & Type Check`, `Test (with coverage)`, `Test`, `CodeRabbit`) until completion.
