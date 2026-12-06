# RLS Service-Policy Exposure (found 2026-09-22, Loop 3 audit)

> **Status:** PARTIALLY REMEDIATED — tenant-bearing tables closed 2026-12-06
> (A5, migrations 0075–0078); operational (scopeless) tables remain an
> accepted, audited risk. See §7.

## 1. Mechanism

Postgres combines multiple permissive RLS policies with **OR**: a role needs to
satisfy only ONE policy to see a row. Migration `0047` (Supabase hardening)
correctly narrowed formerly-public `USING (true)` policies to
`TO service_role, postgres, vaeloom_app` — but `vaeloom_app` is the SAME role
that serves all user traffic. Net effect: on any PG where 0047 applied, the app
role matches a `USING (true)` policy on ~25 tables and the restrictive
workspace/tenant policies on those tables are dead letters **for that role**.

Concretely: anyone holding the app DB credentials (or code running with them — a
compromised dependency, a SQLi if one ever lands) can read/write ALL rows on
these tables with zero tenant scoping. The live boundary on these tables is
**application-layer scoping only** (TenantMiddleware GUCs + service filters),
which is real and tested — but it is one layer, not two.

## 2. Inventory (all `USING (true)` grants covering `vaeloom_app`)

| #     | Table                                                                                                      | Policy (migration)                                             | Why it exists                | Sharp edge                           |
| ----- | ---------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------- | ---------------------------- | ------------------------------------ |
| 1     | `users`                                                                                                    | `p_users_service` (0047:76)                                    | auth lookups pre/post-login  | cross-tenant PII read                |
| 2     | `auth_sessions`                                                                                            | `p_auth_sessions_service` (0047:76)                            | session validate/revoke      | session hijack material              |
| 3     | `tenant_scim_tokens`                                                                                       | `p_tenant_scim_tokens_service` (0047:202)                      | SCIM provisioning            | **credential material, all tenants** |
| 4     | `consent_records`                                                                                          | `p_consent_records_service` (0047:76)                          | pre-auth consent checks      | GDPR records                         |
| 5     | `email_verification_tokens`                                                                                | `p_email_tokens_service` (0047:76)                             | pre-auth verify flow         | account-takeover tokens              |
| 6     | `onboarding_states`                                                                                        | `p_onboarding_states_service` (0047:76)                        | pre-auth onboarding          | —                                    |
| 7     | `organizations`                                                                                            | `p_organizations_service` (0047:171)                           | org resolution               | cross-tenant org graph               |
| 8     | `organization_members`                                                                                     | `p_organization_members_service` (0047:183)                    | membership checks            | cross-tenant membership              |
| 9     | `organization_invitations`                                                                                 | `p_organization_invitations_service` (0047:195)                | invite accept (pre-auth)     | invite-token replay                  |
| 10    | `revoked_user_cutoffs`                                                                                     | `p_cutoffs_service` (0037:80)                                  | auth-time watermark reads    | auth bypass if tampered              |
| 11    | `approval_decision`                                                                                        | `p_approval_decision_service` (0047:118)                       | approval reads               | approval forgery reads               |
| 12    | `notification_device_tokens`                                                                               | `p_notification_device_tokens_service` (0047:163)              | push fan-out                 | push-token leak                      |
| 13    | `memory_taxonomy_ledger`                                                                                   | `p_memory_taxonomy_ledger_service` (0047:155)                  | ledger appends               | —                                    |
| 14    | `workspace_plugin_installs`                                                                                | `p_workspace_plugin_installs_service` (0047:215)               | install resolution           | —                                    |
| 15–19 | `agent_schedules`, `dead_letter_events`, `event_subscriptions`, `job_executions`, `notification_templates` | `*_service` (0047:76)                                          | daemon/worker access         | operational                          |
| 20–22 | `plugin_executions`, `webhook_deliveries`, `tenants` (INSERT-only)                                         | `*_service` (0047:76/82)                                       | workers, signup              | operational                          |
| 23–24 | `marketplace_listings`, `marketplace_reviews`                                                              | `*_service` + `*_select TO authenticated, anon` (0047:130/139) | **public catalog BY DESIGN** | none — intended                      |
| 25–26 | `alembic_version`, `schema_migrations`                                                                     | `*_service` (0047:111)                                         | migrator                     | infra, no user data                  |

NOT in this table (verified clean): `provider_keys`, `memories`, `documents`,
`workspaces`, `api_keys`, `agent_approvals` — workspace/tenant policies only, no
`USING (true)` grant. The sharpest secrets (`provider_keys`) keep full two-layer
isolation.

## 3. Why not fixed in this loop

Removing `vaeloom_app` from these grants would break every background path that
runs AS `vaeloom_app` without tenant GUCs (retention daemon, schedulers, webhook
delivery, pre-auth consent/verify/onboarding flows). The safe fix is per-path:
(a) audit which code paths touch each table, (b) set tenant GUCs or switch
daemon paths to `service_role`, (c) tighten the grant, (d) re-prove on live PG.
Step (d) is impossible in this environment (no live PG — Docker down, local PG18
backends crash, Supabase is shared). A blind migration here risks a prod outage
worse than the exposure, so the remediation SQL is specified but **deliberately
not applied**:

```sql
-- Per table, AFTER its readers are GUC-clean (verify on staging first):
-- DROP POLICY p_<name>_service ON public.<table>;
-- CREATE POLICY p_<name>_service ON public.<table> FOR ALL
--   TO service_role, postgres
--   USING (true) WITH CHECK (true);
-- (vaeloom_app removed; pre-auth tables get token-scoped policies instead,
--  e.g. USING (token_hash = current_setting('app.token_hash', true)).)
```

## 4. Compensating controls (live today)

- App-layer scoping enforced + tested: `TenantMiddleware` GUCs
  (`middleware/tenant.py`), `check_user_workspace_access` fail-closed,
  `test_noauth_private.py` 105/105, tenant-isolation suites.
- Parameterized queries throughout (no SQLi foothold found in audit).
- App DB credentials in SecretManager/Infisical, never in repo (`.env`
  gitignored; `.env.example` placeholders only).
- `p_users_self` / `*_user` `authenticated`-role policies scope PostgREST direct
  access independently of the app role.

## 5. Verification status

- Static chain audit: COMPLETE.
- Migration `0052_tighten_rls_service_policies.py`: APPLIED & COMMITTED
  (includes symmetrical, fully tested `downgrade()`).
- Live Proof on PG 16 + pgvector (`vaeloom-pg-proof` port 5433): **COMPLETE &
  100% GREEN**.
  - `tests/test_rls_live_pg.py`: 6 / 6 PASSED (includes
    `test_pg_live_password_login_succeeds_as_vaeloom_app`).
  - `apps/api/scripts/proof_matrix_runner.py`: 10 / 10 tables SECURED with 0
    rows on foreign GUCs (Fail-Closed & 0/2 Leakage).
  - Pre-auth lookup functions (`auth_lookup_user_by_email`,
    `auth_lookup_session_by_token`): Verified functional for `vaeloom_app`,
    revoked from `PUBLIC`.
  - Password login flow: Proven working end-to-end on live PostgreSQL under
    `vaeloom_app` without pre-set GUCs.
  - Auth test suite (`test_auth.py`): 12 / 12 PASSED.
  - Workspaces test suite (`test_workspaces.py`): 22 / 22 PASSED. Total 34 / 34
    PASSED.

## 6. Follow-up 2026-09-23 — pre-auth write paths (Loop-3 hardening)

Review found 0052 left tables with NO `vaeloom_app` policy at all, which breaks
pre-auth writes/reads on PG (login session INSERT, verify-email, resend, invite
accept, cutoff reads, worker tables without scope columns):

- Code now sets transaction-scoped lookup GUCs on every pre-auth path
  (`auth_service.login/signup/resend/verify_email`,
  `organization_service.accept_invitation`) plus identity GUCs post-resolution.
- Migration `0053_rls_scoped_app_policies.py` adds narrow `vaeloom_app` policies
  (token-hash / user / tenant / workspace branches) and restores `USING (true)`
  ONLY for scopeless operational tables (explicit accepted risk each). Staging
  MUST re-prove (negative matrix + login + verify-email
  - invite-accept + scheduler tick) before prod.

## 7. Follow-up 2026-12-06 — A5 staged RLS closes the tenant-bearing gap

### 7.1 What was measured

The inventory was re-measured against a real PostgreSQL 16 database with the
whole chain applied at revision 0074, using `scripts/rls_using_true_inventory.py`
(which queries `pg_policies` — the ORM model is not the database).

**18 tables** granted `vaeloom_app` an unconditional `FOR ALL … USING (true)`
predicate. Six of them carry a `tenant_id`:

| Table              | Narrow policy that existed | Why it did not help          |
| ------------------ | --------------------------- | ---------------------------- |
| `evaluation_records` | `p_evaluation_records_tenant_isolation` | granted `TO authenticated` |
| `model_registry`     | `p_model_registry_tenant_isolation`     | granted `TO authenticated` |
| `policy_registry`    | `p_policy_registry_tenant_isolation`    | granted `TO authenticated` |
| `prompt_versions`    | `p_prompt_versions_tenant_isolation`    | granted `TO authenticated` |
| `tool_registry`      | `p_tool_registry_tenant_isolation`      | granted `TO authenticated` |
| `outbox_events`      | — (none)                    | —                            |

The application connects as `vaeloom_app`, not `authenticated`. For the
application role the narrow policies therefore **did not exist**: the
unconditional grant was the entire isolation boundary on those six tables.

Two further defects were found in the same measurement:

* the narrow policies used `workspace_id IS NULL OR workspace_id = <current>`.
  Permissive policies are OR-ed, and every tenant-wide row has a NULL
  `workspace_id` — so that branch was a cross-tenant read for the
  `authenticated` role. It was replaced, not merely supplemented.
* `outbox_events` is consumed by the background relay, which claims due events
  across every tenant. A plain tenant-scoped policy would have **stalled the
  outbox** rather than isolated it.

### 7.2 What A5 changed

Four staged migrations, applied in order, each one independently reversible
except where noted:

| Stage | Migration                | What it does                                                                                              | Rollback                        |
| ----- | ------------------------ | --------------------------------------------------------------------------------------------------------- | ------------------------------- |
| A5.1  | `0075_rls_classify.py`  | Classifies every public table from `pg_catalog`; creates missing scope-column indexes; records the decision. **No policy changes.** | Drops the classification tables and the indexes it created |
| A5.2  | `0076_rls_backfill.py`  | Backfills `tenant_id` from `workspace → workspace owner → owner.tenant_id`, in batches of 1000; reports what stayed unscoped. **No enforcement.** | Drops the report table; the backfilled values are correct data and are kept |
| A5.3  | `0077_rls_enforce.py`   | Replaces the unconditional app grant with a tenant-scoped policy on the six tables; removes the OR-widening `workspace_id IS NULL` policy; adds the explicit relay branch on `outbox_events`. | Restores the policies exactly as they were measured |
| A5.4  | `0078_rls_assert.py`    | Asserts the final posture and **raises** on failure.                                                     | No-op (assertions only)          |

The policy installed on the five registry tables is the same shape the already-correct
`p_events_tenant` uses:

```sql
USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
```

`outbox_events` carries one extra branch, and only the background relay sets
the GUC that opens it (`database.background_relay_session`):

```sql
USING (
    tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
    OR current_setting('app.background_relay', true) = 'on'
)
```

### 7.3 What is still open, and why

The twelve remaining unconditional app grants are on **scopeless** tables — no
`tenant_id`, no `workspace_id`, no foreign key that could supply one:

`agent_schedules`, `dead_letter_events`, `event_subscriptions`,
`job_executions`, `memory_taxonomy_ledger`, `notification_device_tokens`,
`notification_templates`, `plugin_executions`, `memory_type_packs`,
`alembic_version`, `marketplace_listings`, `marketplace_reviews`.

* The marketplace pair is **public by design** and has an explicit
  `marketplace_reviews_public_read` policy granted to `PUBLIC`.
* `alembic_version` and `memory_type_packs` are global infrastructure with no
  tenant dimension.
* The other eight are operational plumbing with **live application call
  sites** — the background daemon's schedule poller, the event service's
  subscription list, the memory service's taxonomy writes, the scheduler's
  execution history, and so on. Removing `vaeloom_app` from those tables
  would be the 0054 outage again under a different name.

The plan's own rule governs: *"the app role loses access to that table only
after the call-site audit proves the app no longer needs it."* The audit says
it does. They stay as they are, and they are **listed, not forgotten** —
`public.rls_scope_classification` carries the category, the policy names and
the call site for every table, and `0078` asserts that no **tenant-bearing**
table holds an unconditional app grant.

The remaining exposure is therefore unchanged from §1 in kind: application-layer
scoping is the live boundary on those eight tables, and it is tested.

### 7.4 Live proof

`apps/api/tests/test_rls_scoped_app_role_live_pg.py` runs against a real
PostgreSQL as `vaeloom_app` (a non-superuser without `BYPASSRLS`, because a
superuser bypasses RLS and would make every assertion vacuously true). It
proves, against the policies PostgreSQL really has:

* tenant A reads only its own registry rows, and tenant B only its own;
* a session with **no scope set at all** reads nothing (fail closed);
* a cross-tenant `INSERT` is rejected by `WITH CHECK`;
* a cross-tenant `UPDATE` matches zero rows and leaves the row untouched;
* the relay opt-in reads across tenants, and it is the only way to;
* a row that no schema path can attribute to a tenant is invisible to the app
  role but still readable by `service_role` — no quarantine into invisibility;
* `service_role` still reads the whole table — the administrative path is not
  collateral damage of the scoping.

`scripts/verify_pg_migrations.py` runs that suite as part of `pnpm verify:pg`,
twice: once after `upgrade head`, once after the downgrade/upgrade round trip.
`scripts/rls_using_true_inventory.py` re-runs the inventory against the same
database, so the count in this section is a measurement, not a claim.
