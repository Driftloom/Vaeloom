# Bundled Skill Installation & Catalog-Inheritance Upgrade — Design Spec

> **Status:** Draft for user review · **Date:** 2026-12-07 · **Branch:** `fix/sync-resume-skill-directives` · **Approach:** 1 (Aligned install flow + historical-hash catalog fallback)

## 1. Purpose and Understanding

Installing a bundled catalog skill from the Vaeloom web UI previously copied `markdown_doc` into `workspace_capabilities.config`. Four separate backend readers then gave any non-empty `config["markdown_doc"]` strict precedence over `SKILL_CATALOG`:

- [skill_injection.py](../../../apps/api/src/api/services/skill_injection.py) (`_resolve`)
- [capabilities.py](../../../apps/api/src/api/routers/capabilities.py) (`_to_list_item`, `_effective_trust_class`, `test_capability`)
- [agents.py](../../../apps/api/src/api/routers/agents.py) (`test_capability`)

Because of that precedence without version tracking, existing workspace installs of `resume-quantifier`, `resume-bullet-writer`, and `resume-optimization` stayed frozen on superseded estimation rules and `[X]`/`[Y]`/`[Z]` template slots even after catalog updates shipped.

**Success criteria and constraints:**

1. Unchanged pre-PR #122 workspace installs across all `28` bundled skills—whether stored from `origin/master` `SKILL_CATALOG` commits, web `SEED_CAPABILITIES` fallback documents (including `60ce5d3e...` for `resume-optimization`), or PR #122 catalog baseline digests—automatically resolve to live `SKILL_CATALOG` instructions (`trust_class = "core_trusted"`, `source = "catalog"`) now and across future catalog changes via the `41` digests recorded in `LEGACY_BUNDLED_DOC_SHA256S`.
2. Workspaces that customized any skill document (even by one character) retain their exact workspace-authored instructions (`trust_class = "community"`, `source = "workspace"`).
3. All new bundled installs created from PR #122 onward omit `config["markdown_doc"]` on write (`useSkillActions.install()` + `normalize_bundled_skill_config()`), so future installs inherit live catalog updates dynamically without digest maintenance until a user saves custom edits; future catalog PRs retain superseded digests in `LEGACY_BUNDLED_DOC_SHA256S` when modifying bundled `SKILL_CATALOG` text if raw or bypassed DB rows exist.
4. No Alembic migration (`0071+`) is added, avoiding revision collisions with in-flight local `master` migrations (`0071`–`0078`).
5. Keep `SKILL_CATALOG` aligned (`28` skills) with `Driftloom/vaeloom-skills` cross-repo fidelity checks (`0` failures).

## 2. Architecture & Component Flow

```mermaid
flowchart TD
    Install["Web / API Install (category='skill')"] --> CheckBundled{"Bundled & doc unchanged?"}
    CheckBundled -- Yes --> OmitDoc["Store config without markdown_doc"]
    CheckBundled -- No --> SaveDoc["Store custom config.markdown_doc"]
    DB["workspace_capabilities row"] --> Resolve["resolve_skill_markdown(name, config)"]
    OmitDoc --> DB
    SaveDoc --> DB
    Resolve --> LegacyCheck{"Matches current or legacy catalog hash?"}
    LegacyCheck -- Yes / Blank --> ReturnCatalog["Return (catalog.markdown_doc, is_workspace_authored=False)"]
    LegacyCheck -- Custom text --> ReturnWorkspace["Return (raw_doc, is_workspace_authored=True)"]
```

### 2.1 Historical Catalog Digests & Shared Helpers (`skill_catalog_service.py`)

Add a normalization helper and immutable historical digest map in `apps/api/src/api/services/skill_catalog_service.py`:

- `_normalize_skill_doc_sha256(doc: str) -> str`: Normalizes `\r\n` and `\r` to `\n`, strips leading/trailing whitespace, and computes lowercase hex SHA-256.
- `LEGACY_BUNDLED_DOC_SHA256S: dict[str, frozenset[str]]`: Records all `41` normalized SHA-256 digests across all `28` bundled skills (`origin/master` `SKILL_CATALOG` commits, web `SEED_CAPABILITIES` fallback documents including `60ce5d3e4233d6266117adfd33b4a83d01aa8fb1fe24ccd222da8cdc7aa662f0` for `resume-optimization`, and the PR #122 catalog baseline digests), so unedited pre-PR #122 workspace installs across all `28` bundled skills inherit live catalog updates now and across future catalog changes. All new bundled installs created from PR #122 onward omit `config["markdown_doc"]` on write (`useSkillActions.install()` + `normalize_bundled_skill_config()`), so future installs inherit dynamically without digest maintenance; future catalog PRs retain superseded digests in `LEGACY_BUNDLED_DOC_SHA256S` when modifying bundled `SKILL_CATALOG` text if raw or bypassed DB rows exist. Representative superseded/baseline digests for the updated resume skills:
  - `resume-quantifier`: `930cfeee844fa36e1e274d99be85205add51832f848188dc14f7d6fb76d1710a` (`origin/master`), `a4e2037de7c51c9354799033699e1749019fd93e48e4f4e810fd76f1c803f228` (PR #122 baseline)
  - `resume-bullet-writer`: `345e8271d169bc6455787a6434a88ca0833ffc0a13b8d31d475860be3750bf4e` (`origin/master`), `2fc87cf5296eed980e1659d6a0fa0cd46fe349b2285ac185aabaaac9307d070d` (PR #122 baseline)
  - `resume-optimization`: `d1bf70e50794a9e85b81b0e08b9c7866497970fa2f94f5a06c726cce6af76abe` (`origin/master`), `60ce5d3e4233d6266117adfd33b4a83d01aa8fb1fe24ccd222da8cdc7aa662f0` (web `SEED_CAPABILITIES` fallback), `7fba9c8fea143330b7727f9772f3da2d9be156b6d742dcc8a7f3fd7ea2065a3a` (PR #122 baseline)
- `resolve_skill_markdown(name: str, config: dict[str, Any] | None) -> tuple[str, bool]`:
  - Coerces `config` safely to `dict` and reads `markdown_doc` only if it is a non-empty stripped `str`.
  - Looks up `catalog = get_catalog_entry(name)`.
  - Returns `(catalog.markdown_doc if catalog else "", False)` when stored `markdown_doc` is empty or absent.
  - When `catalog` exists and `_normalize_skill_doc_sha256(raw_doc)` matches either `_normalize_skill_doc_sha256(catalog.markdown_doc)` or `LEGACY_BUNDLED_DOC_SHA256S.get(catalog.slug, ())`, returns `(catalog.markdown_doc, False)`.
  - Otherwise returns `(raw_doc, True)` so every workspace edit wins untouched.
- `normalize_bundled_skill_config(name: str, config: dict[str, Any] | None) -> dict[str, Any]`:
  - Copies `config` safely and omits `"markdown_doc"` when `name` matches a catalog entry and the submitted `"markdown_doc"` is blank or matches the current or legacy bundled catalog hash.
  - Leaves any workspace-authored `"markdown_doc"` intact.

### 2.2 Uniform Read Seams

Replace duplicated inline `config.get("markdown_doc") or catalog.markdown_doc` logic with `resolve_skill_markdown(...)`:

- **`skill_injection.py` (`_resolve`)**: Resolves `(markdown_doc, is_workspace_authored) = resolve_skill_markdown(row.name, config)`. When `not trust_class`, applies `catalog.trust_class` if `catalog and not is_workspace_authored` else `WORKSPACE_AUTHORED_TRUST`. Sets `source = "workspace" if is_workspace_authored else ("catalog" if catalog else "workspace")`.
- **`routers/capabilities.py` (`_effective_trust_class`, `_to_list_item`, `test_capability`)**: Uses `resolve_skill_markdown(c.name, config)` so `GET /capabilities?category=skill&include_catalog=true` and `POST /capabilities/{id}/test` report the exact same `markdown_doc` and `trust_class` as runtime injection.
- **`routers/agents.py` (`test_capability`)**: Unpacks `(markdown_doc, is_workspace_authored) = resolve_skill_markdown(cap_name, config)` so `result_data["source"]` reports `"workspace"` when customized and `"catalog"` when unedited (falling back to `"workspace"` for uncatalogued installed rows or `"none"` when neither installed nor in the catalog).
- **`_serialize_cap` (`GET /capabilities/{cap_id}`)**: Continues returning raw stored DB `CapabilityResponse` fields unchanged (`frontend skills pages consume GET /capabilities?category=skill&include_catalog=true` -> `_to_list_item`, with zero callers of `capabilitiesApi.get`).

### 2.3 Install & Edit Write Alignment

- **Web install (`apps/web/src/components/capabilities/skills/useSkillActions.ts`)**:
  - When `row.bundled === true`, `install()` stops sending `markdown_doc` in `capabilitiesApi.create({ config: ... })`, keeping `{ tags, autonomy, required_scope }`.
  - When `row.bundled === false` (custom or unbundled local skill), `install()` continues sending `markdown_doc: row.item.markdownDoc`.
  - `saveDoc()` continues calling `capabilitiesApi.update(row.item.id, { config: { markdown_doc: doc } })`.
- **API write handlers (`apps/api/src/api/routers/capabilities.py`)**:
  - `create_capability`: For `category == "skill"`, runs `normalize_bundled_skill_config(name, payload.config)` after `_validate_config_claims` so older cached clients or API scripts installing an unedited bundled copy also store a clean catalog-inheriting row.
  - `update_capability`: For `category == "skill"` when `"markdown_doc"` appears in `config_patch`, runs `normalize_bundled_skill_config(cap.name, merged_cfg)` so re-saving unmodified catalog text reverts cleanly to live catalog inheritance, while any edited text persists verbatim.

## 3. Error Handling & Edge Cases

- **Missing or malformed `config`:** `None`, non-dict values, non-string `markdown_doc`, and whitespace-only strings never raise exceptions; all normalize safely to empty/`is_workspace_authored = False`.
- **Cross-platform newlines:** `\r\n` normalization ensures Windows and Linux DB records match legacy catalog SHA-256 digests consistently.
- **Explicit security labels:** Explicit `config["trust_class"]` overrides are preserved verbatim on both catalog and workspace rows (matching existing Vaeloom runtime behavior in `skill_injection.py`, `capabilities.py`, and integration tests); whenever `config["trust_class"]` is omitted, workspace-authored docs default to `"community"` (never auto-elevated to catalog `"core_trusted"`).
- **Non-markdown patches:** Toggling `enabled`, updating `autonomy`, or editing `required_scope` leaves unrelated `config["markdown_doc"]` entries intact.

## 4. Verification Strategy

1. **Backend unit and integration tests (`apps/api/tests/test_skill_catalog.py`, `apps/api/tests/test_skill_injection.py`, `apps/api/tests/test_agents_router.py`):**
   - Plant DB rows with exact historical `930cfeee...`, `345e8271...`, and `d1bf70e5...` payloads (plus `\r\n` variant) and verify `_resolve`, `GET /capabilities?include_catalog=true`, `POST /capabilities/{id}/test`, and `agents.py` all yield updated catalog guidance (`source="catalog"`, `trust_class="core_trusted"`).
   - Plant 1-character customized copies of all three skills and existing custom-doc fixtures (`ats-audit`, `resume-tailor`) and verify edits stay preserved verbatim (`source="workspace"`, `trust_class="community"`).
   - Exercise `POST /capabilities` and `PATCH /capabilities/{id}` normalization for unedited bundled text vs workspace edits.
2. **Frontend spec (`apps/web/src/app/workspace/[workspaceId]/capabilities/page.spec.tsx`):**
   - Verify `bundled: true` catalog installs omit `markdown_doc` from `POST /capabilities` `config` so they track catalog updates.
   - Verify `bundled: false` installs persist `markdown_doc` cleanly without falling back to `doc`.
3. **Repository and cross-repo gates:**
   - Run Vaeloom skill pytest suite, `ruff check`, `mypy`, web Jest/TypeCheck/Lint, and `vaeloom-skills` cross-repo `verify_all.py`.
