# Modules 01 & 02 — Enterprise Authentication and Tenant Isolation

Status: DRAFT — Phase 1 (CEO) complete; Design complete; DX complete; Eng complete; awaiting Final Approval Gate
Version: 3 (v2 after adversarial CEO review; v3 adds the Eng security amendments: SCIM auth, role source, CSRF predicate, SAML replay placement)
Branch: `master` @ `3f393d6e`
Date: 2026-12-05
Author: agent session (verified against repository code, not the feature inventory)
Review pipeline: `/autoplan` — CEO → Design → DX → Eng → single Final Approval Gate
Review mode: SELECTIVE EXPANSION
Dual-voice status: `[subagent-only]` — Codex CLI is not installed. No Codex output is fabricated.

---

## 0. What changed from v1, and why

v1 of this plan was a feature-gap inventory. The adversarial CEO review found that
it misstated its own headline P0, missed the actual tenancy P0, scheduled its
declared foundation last, and packaged three to four release trains as one plan.
Every load-bearing claim below was re-checked against the repository after that
review. The following v1 claims were **wrong and are retracted**:

| v1 claim | Reality | Evidence |
|---|---|---|
| G-02: password reset does not revoke sessions | **Already implemented.** Reset marks every `ACTIVE` session `REVOKED`, writes the user cutoff, and mirrors revocation to Redis. | `apps/api/src/api/services/auth_service.py:1224-1231` |
| B2: `p_tenants_select` is `TO public USING (true)` | **Scoped in the upgrade.** The open policy is in the **downgrade**, not at head. | `apps/api/alembic/versions/0052_tighten_rls_service_policies.py:206-214` (upgrade) vs `:284-286` (downgrade) |
| A8: no last-used/IP column | **`AuthSession` already has `last_activity`, `ip_address`, `user_agent`, `family_id`.** v1 proposed a duplicate `last_used_at`. | `apps/api/src/api/models/schema.py` (`class AuthSession`) |
| A1: password policy requires special characters | **`require_special_chars` defaults `False`.** No policy object is applied on any write path. | `apps/api/src/api/services/tenant_settings.py:15-19` |
| "Verified against repository code" | True for the baseline suite counts; false for four load-bearing claims above. v2 adds a claims ledger with file:line marks. | This document, §2 |

The plan is now organised as **five release trains with explicit phase gates**.
Train A (tenancy correctness + staged RLS) must pass its gate before Train B
starts. The user's full requirement list is preserved; it is sequenced, not
deleted. Nothing in this plan is claimed as done until its acceptance test is
green.

---

## 1. Executive summary

The product is further ahead than the inventory claims on some axes and further
behind on the one axis that matters most.

**Already real:** password login, atomic lockout, TOTP MFA with hashed recovery
codes, refresh-token rotation with family revocation, session listing and
revocation, password reset **including session revocation**, email-verification
tokens, OIDC (Google/Microsoft), signed SAML assertions, SCIM 2.0 Users, tenant
contextvars, PostgreSQL RLS with schema-wide coverage assertions, a queue worker
that propagates tenant context, and encrypted BYOK storage.

**The actual tenancy P0:** signup assigns every new user to one shared
`default` tenant (`auth_service.py:147-159`). Per-customer provisioning exists
(`services/tenant_provisioning.py`) but is wired only to the admin console
(`routers/admin_console.py:128-149`). The product's primary acquisition path
does not create tenants. Every RLS test therefore exercises a tenant model the
product does not create for normal users.

**The second P0:** workspace invitations are tenant-blind and fake
(`routers/workspaces.py:275-296`). The endpoint looks up any user by email,
inserts a `WorkspaceUser` row without a tenant check, swallows every exception,
sends no email, creates no invitation record, and returns `"Invitation
successfully sent"`.

**The third P0:** SAML JIT provisioning creates users with no `tenant_id` and no
workspace (`routers/auth.py:751-756`), and the SAML response is not checked for
`InResponseTo`/`RelayState`, so a signed assertion can be replayed and can create
an orphan account.

**The fourth P0:** email verification is never enforced. Signup mints a token but
sends no email; `resend_verification` mints a token but sends no email; login
never checks `email_verified`. Sending the email without enforcement changes no
security property.

**The fifth P0:** the rate limiter runs **outer** to Auth and Tenant
(`main.py:409-416`), so `request.state.tenant_id` and `user_id` do not exist when
it buckets. A tenant dimension cannot be added without moving it.

**The sixth P0:** new public endpoints must be added to both
`auth.PUBLIC_PATHS` and `csrf.SKIP_PATHS`, or they return 403. v1 never
mentioned this invariant.

What follows is a correctness-first programme: make tenancy real, finish the
isolation boundary, then harden authentication, then add enterprise depth, then
billing, then UI.

---

## 2. Claims ledger (every load-bearing claim, with evidence)

Legend: **V** = verified in this session by reading code or running the command;
**U** = unverified / requires a live environment; **R** = retracted (was wrong).

| # | Claim | Mark | Evidence |
|---|---|---|---|
| L-01 | Scoped auth/tenancy suite passes | V | `83 passed, 4 skipped, 38 warnings in 88.26s` (serial, `-o addopts=""`); re-run by the CEO reviewer reproduced counts in 66.72s |
| L-02 | Signup uses a shared `default` tenant | V | `auth_service.py:147-159` |
| L-03 | Tenant provisioning exists but is admin-only | V | `services/tenant_provisioning.py:18-88`; `routers/admin_console.py:128-149` |
| L-04 | Workspace invites are tenant-blind and do not send email | V | `routers/workspaces.py:266-304` |
| L-05 | SAML JIT creates users without `tenant_id`/workspace | V | `routers/auth.py:751-756` |
| L-06 | SAML has no `InResponseTo`/`RelayState` replay check | V | `services/saml.py` has `NotBefore`/`NotOnOrAfter`/audience only; grep for `InResponseTo` returns nothing |
| L-07 | Password reset already revokes sessions + cutoff | V | `auth_service.py:1224-1231` |
| L-08 | Email verification is never enforced at login | V | `email_verified` appears only at signup, verification, and the resend guard; no login check |
| L-09 | No verification-email sender exists | V | `email_service.py` exposes `send_email`, `send_organization_invitation`, `send_password_reset_email` only |
| L-10 | `PasswordPolicy` is not applied anywhere | V | grep for `PasswordPolicy`/`validate_password` returns only the model definition; Pydantic enforces length ≥ 8 only |
| L-11 | `max_concurrent_sessions`/`session_timeout_minutes` are never read | V | grep returns only `tenant_settings.py` definitions |
| L-12 | `AuthSession` already has `last_activity`/`ip_address`/`user_agent` | V | `models/schema.py` (`class AuthSession`) |
| L-13 | Rate limiter runs outside Auth/Tenant | V | `main.py:409-416` comment says so; Starlette runs last-added first |
| L-14 | `p_tenants_select` is scoped at head | V | `0052:206-214`; open policy is `0052:284-286` downgrade |
| L-15 | `vaeloom_app USING (true)` remains on scopeless tables | V | `0053:192-208`, `0054:57`, `0055:56`, `0056:191-193`, `0068:177` |
| L-16 | Tenant status is not checked on login/refresh | V | login checks `user.status` only; `Tenant.status` used only by provisioning |
| L-17 | SCIM has Users, no Groups | V | `services/scim.py`; no `/v2/Groups` |
| L-18 | Billing marks active subscriptions `paid` and hardcodes prices | V | `billing_service.py:63-89` (`plan_prices`, `$0.01/unit`, `"status": "paid" if active`) |
| L-19 | Invoice download returns a JSON stub | V | `routers/billing.py:61-77` |
| L-20 | BYOK and IdP secrets would share one Fernet key | V | `provider_key_service.py:11,61,134` uses `encrypt_value`/`decrypt_value` |
| L-21 | JWT issuance is HS256 with a shared secret | V | `auth_service.py:1234-1246` (`settings.jwt_algorithm`, default HS256) |
| L-22 | SAML/OIDC config is process-global | V | `settings.sso_providers[...]` / env in `routers/auth.py:634-727` |
| L-23 | No passkey/WebAuthn, magic-link, HIBP, risk, or step-up code | V | repository-wide grep; only a composio catalog description mentions passkeys |
| L-24 | No Redis Bloom code | V | repository-wide grep |
| L-25 | New-endpoint allowlists are narrow and must agree | V | `middleware/auth.py:22-68`; `middleware/csrf.py:65-66`; AGENTS.md invariant #4 |
| L-26 | Login audit is request-level, not identity-level | V | `services/audit.py:164` writes `METHOD:status`; no auth-event sink |
| L-27 | `WorkspaceUser.role` casing is inconsistent | V | invites write `dto.role.lower()` (`workspaces.py:291`); checks compare upper `ADMIN`/`OWNER` (`:260`) |
| L-28 | Playwright Chromium is required for PDF and returns 503 if absent | V | `document_builder.py:32-76`; AGENTS.md §5 |
| L-29 | Full backend suite was not run in this session | U | no full-suite number is claimed |
| L-30 | Live PostgreSQL RLS was not run in this session | U | `pnpm verify:pg` requires Docker; not exercised |
| L-31 | Frontend tests were not run in this session | U | 71 test files exist; not exercised |
| L-32 | Compliance artifacts (SOC 2, DPA, subprocessors, residency, SLA) do not exist | U | not found in repo; must be confirmed with the business |
| L-33 | Login ships three unbacked capability pills | V | `apps/web/src/app/(auth)/login/page.tsx:215` |
| L-34 | Post-login destination is `workspaces[0]` | V | `login/page.tsx:115-124` |
| L-35 | Login OTP input has no `inputMode`/`maxLength` | V | `login/page.tsx:264-272` |
| L-36 | Radius drift exists across auth card, Panel, Card, tokens | V | `DESIGN.md:24-26`; `Panel.tsx:36`; `Card.tsx:31`; `globals.css:45-48`; `login/page.tsx:255` |
| L-37 | `text-2xs` is implemented in Tailwind (10px) | V | `apps/web/tailwind.config.ts:267`; used across ui-kit |
| L-38 | The ui-kit touch floor is 24px, not 44px | V | `touchTarget.ts`; `docs/frontend/design-system.md:174-175` |
| L-39 | `Modal` already provides trap/scroll-lock/dialog semantics | V | `Modal.tsx:26,44-47` |
| L-40 | Admin currently has four `text-xl` sections | V | `admin/page.tsx:214-303` |
| L-41 | No `animate-stagger` exists; `shadow-glow` does on auth | V | repo grep; `login/page.tsx:194` |
| L-42 | CSRF challenges every mutating request; only `/scim` is skipped; API-key writes still need CSRF | V | `csrf.py:66,139-156`; `test_csrf.py:71` |
| L-43 | Auth does not fall back to the session cookie when a Bearer header is present | V | `auth.py:154-161`; `main.py:396-398` |
| L-44 | `error.code` is the integer HTTP status; request id is header-only outside debug | V | `exception_handler.py:53,171-177`; `log.py:31-33` |
| L-45 | The spec is 296 paths / 364 operations; docs quote four other counts | V | `specs/api/openapi.yaml`; `README.md:16,46,57,121`; `API_REFERENCE.md:6` |
| L-46 | Enterprise routes are off by default; all nine enterprise docs are absent | V | `config.py:206`; `main.py:558-571`; `docs/enterprise/README.md:29-39` |
| L-47 | The TS SDK is private, camelCase, untransformed, and its search body mismatches the server model | V | `package.json:4`; `types.ts:20-32`; `client.ts:66-69`; `schemas/memory.py:169-184` |
| L-48 | The Python SDK pagination model does not match the memory list envelope | V | `models.py:60-70`; `memory.py:135-140` |
| L-49 | Idempotency covers only consent, GDPR delete and approvals | V | `idempotency.py:48-59` |
| L-50 | `/api/v1/organizations` is still mounted; Setup docs say `cp .env` and `/v1/health` | V | `main.py:549`; `Setup.md:18,27,111` |
| L-51 | `POST /scim/tokens` has no authentication dependency; `/scim` is in `PUBLIC_PREFIXES`; the router is mounted only when enterprise routes are enabled | V | `services/scim.py:105-129`; `middleware/auth.py:43-46`; `main.py:561-570` |
| L-52 | `require_role("admin")` can never pass for a Vaeloom-issued JWT: `_create_jwt` emits no `roles`, and middleware stores the raw payload | V | `auth_service.py:1234-1246`; `middleware/auth.py:333`; `dependencies.py:19-23,56-64`; `routers/iam.py`; `routers/admin_console.py` |
| L-53 | Rate limiting hashes any unverified `Bearer` value into the bucket key; the API-key branch requires `request.state.user_id`, which is unset before Auth | V | `rate_limit.py:264-265,281-292`; order `main.py:396-416` |
| L-54 | `has_explicit_credential` returns True for any `Authorization` header, while auth only treats `Bearer ` as explicit | V | `session_cookies.py:168-170`; `middleware/auth.py:154-161` |
| L-55 | The RLS exposure doc contradicts itself (header says remediated; inventory and §3 say not applied) and repeats a stale ~25-table count | V | `docs/security/RLS-SERVICE-POLICY-EXPOSURE.md:3-7,25-46,53-60`; `AGENTS.md` |
| L-56 | Two tests pin the broken behavior: API-key writes must 403; a workspace invite returns 201 `"invited"` with no record or membership check | V | `tests/middleware/test_csrf.py:71-81`; `tests/test_workspaces.py:205-216` |

---

## 3. Requirement inventory vs verified reality

Legend: **EXISTS** = implemented and tested; **PARTIAL** = substrate exists but
does not satisfy the requirement end to end; **MISSING** = no implementation
found; **CHALLENGE** = requirement conflicts with correctness or business
decision and is surfaced at the gate.

### 3.1 Module 01 — Authentication & SSO

| # | Requirement | Status | Evidence / gap |
|---|---|---|---|
| A1 | Password policy | PARTIAL | `PasswordPolicy` model (`tenant_settings.py:15-19`, special defaults **False**); no write path applies it. Pydantic enforces length only (`schemas/auth.py:45`). |
| A2 | MFA | EXISTS | `totp_service.py`; setup/enable/verify; hashed recovery codes; `mfa_required` policy forces challenge; all login paths funnel through `issue_login_response`. Gaps: no failure lockout, no disable/re-enroll, no recovery-code regeneration, no audit. |
| A3 | Lockout | EXISTS | Atomic counter + `RETURNING`; 10 failures → 15 min; HTTP 423. Gaps: no admin unlock, no notification, no per-IP dimension. |
| A4 | Reset | EXISTS | Hashed single-use token, constant response, expiry; **already revokes sessions and cutoff** (`auth_service.py:1224-1231`). v1's P0 was wrong. Remaining gap: no reuse/attempt audit. |
| A5 | Verification | PARTIAL | Token minted (`auth_service.py:225-233`, `:761`), but no email is sent and `email_verified` is never enforced at login. |
| A6 | SAML | PARTIAL | Real `services/saml.py` (signxml, signed assertions, NotBefore/NotOnOrAfter/audience), wired at `/auth/saml/*`. Config is process-global; `InResponseTo`/`RelayState` unvalidated; JIT users have no tenant/workspace. |
| A7 | OIDC | PARTIAL | Google + Microsoft with JWKS, issuer/audience, tokeninfo fallback. Not tenant-configurable; no generic discovery. |
| A8 | Session dashboard | EXISTS | `GET /auth/sessions`, `DELETE /auth/sessions/{id}`, `revoke-others`; `ActiveSessions.tsx`; security settings page. `last_activity`/`ip_address` already exist. Gaps: no device trust, no auth-event history. |
| A9 | Login audit | PARTIAL | Request-level `audit_events` only (`audit.py:164`). No identity events for success/failure/lockout/MFA/reset/verification/revocation/risk. |
| A10 | Passwordless | MISSING | No magic link or WebAuthn login. |
| A11 | Distributed token revocation | EXISTS | Redis fast path when `REDIS_URL` set; DB truth (`auth_sessions.status`, `revoked_user_cutoffs`); no process-local denylist; `test_auth_revocation.py`. |
| A12 | SCIM 2.0 | PARTIAL | Users CRUD + tenant bearer token. **No Groups**, no deprovisioning lifecycle, no group→role mapping. |
| A13 | Redis Bloom revocation | CHALLENGE | No Bloom code. Bloom cannot prove membership; a deny-path Bloom revokes valid sessions. Sound use is a negative pre-filter only. Resolve with stakeholder; do not build. |
| A14 | HSM/KMS asymmetric signing | MISSING | HS256 shared secret (`auth_service.py:1234-1246`); verifier tolerates RS256/ES256 from Supabase JWKS but this service neither issues nor publishes JWKS. No KMS/HSM seam. |
| A15 | Adaptive risk auth | MISSING | No device fingerprint, risk score, or policy decision point. |
| A16 | HIBP | MISSING | No k-anonymity range request. |
| A17 | Replay prevention | PARTIAL | Refresh rotation atomic with family revocation. SAML `InResponseTo` unpersisted; no one-time nonce for magic links/passkeys (features absent). |
| A18 | Session concurrency | PARTIAL | `SessionPolicy` exists; never read; `issue_token` never caps or evicts. |
| A19 | Progressive auth disclosure | MISSING | Login renders password + Google + Microsoft together. |
| A20 | Trust badges | MISSING | No badge component. Security page deliberately refuses unbacked badges; new badges must be live-fact-backed. |
| A21 | Passkeys | MISSING | No WebAuthn/FIDO2 dependency or code. |
| A22 | Step-up auth modal | MISSING | No step-up token, dependency, or modal. |
| A23 | Vanity login domains | PARTIAL | `Tenant.domain` column exists; no host→tenant resolution, validation, public context endpoint, or login UI. |

### 3.2 Module 02 — Tenant Isolation & Multi-Tenancy

| # | Requirement | Status | Evidence / gap |
|---|---|---|---|
| B1 | Tenant isolation | PARTIAL | Contextvars + `scoped_session` exist, **but normal signup creates one shared tenant** (`auth_service.py:147-159`), so isolation is not exercised on the production acquisition path. |
| B2 | RLS | PARTIAL | 0047→0056 chain; schema-wide assertion in 0066. `p_tenants_select` is scoped at head (v1 was wrong). `vaeloom_app USING (true)` remains on the scopeless set (0053/0054/0055/0056/0068). Marketplace public by design. |
| B3 | Background context propagation | PARTIAL | Queue worker sets context (`workers/queue_worker.py`); no shared helper; webhook/scheduled/Temporal paths unaudited; no test proving an uncontextualised worker reads zero rows. |
| B4 | Per-tenant rate limits | MISSING | Limiter buckets by user/IP; no tenant dimension; runs **outside** Tenant/Auth (`main.py:409-416`); fail-open on Redis outage. |
| B5 | Remove `USING (true)` | PARTIAL | See L-15. Some tables genuinely lack a scope column; `0054` documents a live-schema incident where `webhook_deliveries`/`dead_letter_events` lacked modeled columns. |
| B6 | BYOK | EXISTS | `provider_keys.encrypted_key`, Fernet, workspace→user→system resolution, badges. Gaps: no envelope/KMS, no per-tenant key policy, no audit row per use. |
| B7 | Tiering | PARTIAL | `Tenant.plan/limits/features`, `subscriptions.plan`, hardcoded `plan_prices`; no catalog endpoint, entitlement dependency, seat enforcement, or feature gate. Billing page labels its catalog illustrative. |
| B8 | Consolidated invoicing | PARTIAL | Invoices derived on the fly; active subscription marked `paid` without payment; download returns a JSON stub; no invoice table, line items, tax, or PDF. |
| B9 | Workspace demarcation | PARTIAL | Workspace shell exists; no persistent tenant name/plan banner or "managed by" marker. |
| B10 | Role badges | PARTIAL | Admin user table renders role/status; workspace shell does not show caller role/tenant. Role casing is inconsistent (L-27). |
| B11 | High-friction transfer confirmation | MISSING | No ownership-transfer flow or typed confirmation. |

---

## 4. Release trains and phase gates

The plan is one programme with five gated trains plus a developer-contract
prerequisite (**A0**). **No train starts before the previous train's gate is
green.** This is the response to P6 (scope unassessable as one plan) without
deleting the user's requirements.

### Train A0 — Developer contract (P0 prerequisite, ships with A)

The DX phase found that no non-browser client can write to the API today, and
the plan would add SSO, SCIM, billing, and transfer endpoints on top of that.
A0 closes the developer contract before new surface area lands. It is not a
separate release; Gate A includes it.

| ID | Work | Acceptance |
|---|---|---|
| A0.1 | CSRF explicit-credential exemption | A mutating request carrying `Authorization: Bearer …` or `X-API-Key` skips double-submit; cookie-auth still requires it. Implementation must test the header prefix directly (`startswith("Bearer ")` or `X-API-Key`); `session_cookies.has_explicit_credential` accepts any `Authorization` header and is not reusable. Tests: bearer POST 201; cookie POST without token 403; forged Bearer + valid cookie 401 (no fallback); `Authorization: Basic …` + valid cookie 403. |
| A0.2 | Error envelope + registry | One body: `{"error":{"code","message","details","request_id","docs_url"},"status","title","type","instance"}` with a string `code`; `request_id` always present; a docs link per code; SCIM uses RFC 7644. Backward-compatible `detail` is retained. |
| A0.3 | OpenAPI + SDK truth | Regenerate OpenAPI for enterprise routes; generate TS types from the spec; fix `searchMemories` and response casing; publish the TS SDK or mark it explicitly unsupported. No public endpoint merges without a spec entry. |
| A0.4 | Local enterprise profile + docs truth | `ENTERPRISE_ROUTES_ENABLED=1` recipe, Keycloak Compose profile, seeded SCIM token; fix the nine phantom enterprise docs and the dead/stale counts; add a CI link check. **Prerequisite:** `POST /scim/tokens` requires a tenant admin, derives `tenant_id` from the caller, and has anonymous-401 / cross-tenant-403 tests; do not publish the recipe before that lands. |

**Gate A (extended):** bearer write 201; cookie write without CSRF 403; every
4xx has a string code + request id; OpenAPI contains the new routes; local
enterprise smoke passes; no dead enterprise link.

### Train A — Tenancy correctness (P0, blocks everything)

| ID | Work | Acceptance |
|---|---|---|
| A1 | Tenant provisioning on signup | Every new signup creates a distinct personal tenant + default workspace + OWNER membership in one transaction; invited signup joins the inviter's tenant only after acceptance. |
| A2 | Tenant-scoped invitations | Invitation record (token hash, expiry, role, tenant, workspace), email sent, acceptance endpoint, RBAC; cross-tenant invite denied; no fake success. |
| A3 | SSO/SAML JIT tenant binding + replay cache | JIT user gets `tenant_id` + workspace + membership from the resolved SSO config; domain must be verified; email collision across tenants denied. Includes the minimal one-time request cache moved from C2: persist the AuthnRequest ID, require a matching `InResponseTo`, consume once, validate `Destination`, and allowlist `RelayState`. |
| A4 | Tenant status gate | SUSPENDED tenant cannot login/refresh/use API; restore works; audited. |
| A5 | Staged RLS completion | Classify → add nullable columns → dual-write/backfill → enforce; per-table; `pnpm verify:pg` at each stage; no invisibility quarantine. |
| A6 | Tenant/user rate limiting | Inner limiter after Tenant+Auth; tenant plan quota + per-user bucket; 429 headers; outage metric. Fix the pre-auth branch that hashes any unverified Bearer value; test that rotating Bearer values cannot mint fresh login buckets and that API-key traffic uses its own bucket. |
| A7 | Endpoint allowlists | Every new public endpoint in both `PUBLIC_PATHS` and `CSRF.SKIP_PATHS`; tests. |
| A8 | Role model | One role enum + `require_role` dependency; decide D-061 (role source); migrate stored casing; owner-offboarding rules. Acceptance includes reachability: a provisioned admin gets 200 on `/admin/tenants`, a member gets 403. |

**Gate A (final):** the A0 acceptance above, plus: SCIM token minting is
authenticated (anonymous 401, cross-tenant 403); a provisioned admin can reach
the admin surface and a member cannot; `Authorization: Basic` + cookie is denied;
a replayed SAML assertion is denied; scoped auth/tenancy suite + new Train A
tests + `pnpm verify:pg` green; manual two-tenant canary (A cannot read B).
Red-run evidence for T1–T3/T6/T7/T10 on `3f393d6e` is attached before the green
run. Stop and review before Train B.

### Train B — Authentication correctness (P0/P1)

| ID | Work | Acceptance |
|---|---|---|
| B1 | Verification email + enforcement | Email sent on signup/resend; `email_verified` enforced for new users (grandfather existing); sensitive actions require verified; resend invalidates prior token. |
| B2 | Session policy | Cap, idle timeout, absolute timeout read from `SessionPolicy`; evict oldest by `last_activity` or deny; race-safe. |
| B3 | MFA lifecycle | Failure lockout, disable/re-enroll, recovery-code regeneration, audit; step-up for disable. |
| B4 | Identity auth events | `auth_events` table; 25 event types; HMAC identifiers; retention job; self/admin read + export. |
| B5 | Password policy + HIBP | One `validate_password` on signup/reset/change; lowercase rule; HIBP k-anonymity, 2 s timeout, fail-open + metric; never log plaintext. |

**Gate B:** every event asserted; lockout/reset/session tests; no plaintext in
logs; password-policy table green.

### Train C — Enterprise identity depth (P1/P2)

| ID | Work | Acceptance |
|---|---|---|
| C1 | Per-tenant SSO configs | `tenant_sso_configs` with KEK/DEK envelope; SAML + OIDC per tenant; env fallback for default tenant; no secret echo. |
| C2 | SAML hardening (extends A3) | Per-tenant IdP metadata rotation; audience/Destination checks against each tenant config; RelayState allowlist policy; unsigned 401. The one-time request cache lands in A3 so Train A does not open a replay window. |
| C3 | SCIM Groups + lifecycle | `/v2/Groups` CRUD, membership, group→role mapping, deprovisioning; tenant isolation. |
| C4 | Passkeys (WebAuthn) | Register/authenticate ceremonies; sign-count regression fails; `passkey_satisfies_mfa` explicit. |
| C5 | Passwordless magic link | Hashed single-use token, 15 min, replay 401, MFA policy still applies. |
| C6 | Risk engine + step-up | Device hash, recent-failure and new-device signals; allow/challenge/deny; step-up JWT scoped 5 min; modal retry. |
| C7 | Asymmetric signing + JWKS | RS256/ES256 signer, `kid`, JWKS, rotation; HS256 only in a bounded migration window. |
| C8 | BYOK hardening | Envelope key, per-tenant `allow_byok`, provider allowlist, audit per use; never return ciphertext/plaintext. |

**Gate C:** SSO replay/unsigned/domain tests; passkey sign-count; step-up scope
separation; JWKS rotation; SCIM isolation.

### Train D — Billing and packaging (P1/P2, gated on a business decision)

| ID | Work | Acceptance |
|---|---|---|
| D1 | Remove fictional `paid` status | Active subscription no longer implies payment; invoice status derives from a payment record. |
| D2 | Plan catalog + entitlements + seats | `GET /billing/plans`, `GET /billing/entitlements`; `require_feature` returns typed 403 `upgrade_required`; seat cap enforced on invite/accept. |
| D3 | Invoice ledger (model-dependent) | If enterprise AR: invoice + line items + tax + payment records + PDF. If self-serve: Stripe Checkout/Billing and derive invoices. No second source of truth. |
| D4 | Async invoice PDF | Generated off the request path, stored tenant-scoped, signed URL; no Chromium dependency on request path. |

**Gate D:** billing model decision recorded; totals reconcile; unpaid ≠ paid;
cross-tenant download 404; PDF starts with `%PDF`.

### Train E — Product surface (P1/P2)

| ID | Work | Acceptance |
|---|---|---|
| E1 | Progressive login | Verified host/domain → tenant brand → email → password → MFA. SSO appears only after tenant context is known; no MFA-before-password (leaks account existence); states specified. |
| E2 | Trust badges | Only live facts with source endpoints; no compliance badge without attestation. |
| E3 | Security settings | Passkeys, sessions (device/IP/last used), auth activity, revoke-all typed confirmation. |
| E4 | Step-up modal | Opens on `403 step_up_required`; retries once; cancel leaves no mutation. |
| E5 | Workspace demarcation | One tenant/workspace switcher (tenant, plan, role) anchored to the breadcrumb + role badge; mobile sheet; no four-chip row. |
| E6 | Ownership transfer | Step-up + typed workspace name + audit; no partial mutation. |
| E7 | Admin console | Members, SSO (test connection), policy, auth events, plans, invoices; loading/empty/error/permission states. |
| E8 | Vanity login domains | Host→tenant resolution, verified-domain-only public context, DNS/TLS runbook. |

**Gate E:** accessibility (keyboard, 4.5:1, 44px), responsive, E2E for login,
step-up, transfer, demarcation.

---

## 5. Target architecture (corrected)

```
                       ┌──────────────────────────────────────────────┐
 Browser / API client  │  Next.js 15 (apps/web)                       │
                       │  login (progressive) · security · admin      │
                       └───────────────┬──────────────────────────────┘
                                       │ HTTPS + CSRF + cookies
                       ┌───────────────▼──────────────────────────────┐
                       │ FastAPI (apps/api)                           │
                       │                                              │
  host ──► TenantResolver│ TenantMiddleware → TenantContext contextvar │
                       │        │                                     │
                       │        ├── AuthMiddleware (JWT/JWKS, step-up) │
                       │        ├── TenantRateLimit (AFTER Tenant/Auth)│
                       │        ├── CSRF middleware                   │
                       │        └── routers: auth, scim, billing, ... │
                       │                                              │
                       │ AuthService ── PolicyEngine (password, session│
                       │   │            MFA, risk, HIBP)              │
                       │   ├── TenantProvisioner (signup, invite, JIT)│
                       │   ├── SessionStore (auth_sessions, rotation) │
                       │   ├── Revocation (Redis set → DB cutoff)     │
                       │   ├── AuthEventSink (auth_events)            │
                       │   └── TokenSigner (HS256 migration → RS/ES)  │
                       │                                              │
                       │ SCIM (Users, Groups) ── Organizations/Roles  │
                       │ Billing (plans, entitlements, invoices/PDF)  │
                       └───────────────┬──────────────────────────────┘
                                       │
              ┌────────────────────────┼────────────────────────────┐
              │                        │                            │
      PostgreSQL (RLS)          Redis (optional)             Object storage
      tenant GUCs, FORCE RLS    outer IP limiter,            invoice PDFs
      auth_events, invoices     inner tenant limiter,        (local/S3)
                                revocation, cache
```

**Correction from v1:** the rate limiter is split. The cheap IP flood limiter
stays outermost. A second limiter is added **before** `TenantMiddleware` so it
executes **after** Auth and Tenant and can see `request.state.tenant_id` and
`user_id`. A single limiter cannot both throttle before crypto and bucket by
tenant; v1 ignored this.

---

## 6. Train A — tenancy correctness (detail)

### 6.1 Signup provisioning (A1)

`signup` currently does:

```python
tenant_result = await db.execute(select(Tenant).where(Tenant.slug == "default"))
tenant = tenant_result.scalar_one_or_none()
if not tenant:
    tenant = Tenant(name="Default", slug="default")
```

Replace with `TenantProvisioner.provision_for_signup(email, display_name, invite_token=None)`:

1. If `invite_token`: validate the invitation (tenant, workspace, role, expiry,
   single use), join that tenant after acceptance; do not create a personal
   tenant.
2. Else: create a tenant with a unique slug derived from the email domain plus a
   short random suffix (`acme-a1b2c3`), `kind="personal"`, `status="ACTIVE"`;
   create a default workspace; create an `OWNER` membership; write an
   `auth_event(tenant_provisioned)`.
3. One transaction. Unique constraint on `slug`; retry once on collision.
4. Existing users stay in the legacy `default` tenant. A backfill is **not**
   automatic: a dry-run report lists users and proposed tenants; an operator
   applies it. Guessing a tenant is the contamination the model prevents.

Acceptance: two signups produce two tenant ids; `GET /auth/me` returns the
caller's tenant; RLS with the caller's GUCs reads exactly one tenant; invited
signup joins the inviter's tenant and cannot see the inviter's other workspaces.

### 6.2 Invitations (A2)

Replace `routers/workspaces.py:266-304` with an invitation service that:

- Resolves the workspace inside the caller's tenant (not just any workspace the
  caller can see).
- Requires OWNER/ADMIN via one `require_role` dependency.
- Creates an `organization_invitations` row (the table already exists) with
  `tenant_id`, `workspace_id`, `email`, `role`, `token_hash`, `expires_at`,
  `invited_by`, `accepted_at=NULL`. Never store the raw token.
- Sends `send_organization_invitation`; if delivery fails, the row remains and
  the response is `202 {"status":"recorded","delivery":"pending"}` — never
  `"successfully sent"`.
- Reveals nothing about whether the email exists: the same response and timing
  for new and existing users. Existing users in another tenant are **not**
  silently added; they must accept, and acceptance is denied if their tenant
  differs unless the invitation is explicitly cross-tenant and the target tenant
  allows it (default: deny).
- Acceptance endpoint validates token hash, expiry, single use, tenant match,
  then creates `WorkspaceUser`/membership with the normalized role enum.

Acceptance: cross-tenant invite returns 403/404 and creates no membership;
non-existent email returns the same 202 and creates an invitation; duplicate
acceptance 400; expired 400; audit event on create/accept/decline.

### 6.3 SSO/SAML JIT (A3)

Resolve the tenant **before** validating the assertion:

1. Determine tenant from the SSO config (per-tenant config in Train C; env
   fallback for the default tenant in Train A) and the email domain. The domain
   must be listed on the tenant and verified.
2. If a user with that email exists in another tenant, return 403
   `identity_belongs_to_another_tenant`; do not link, do not reveal the tenant.
3. If no user: create `User(tenant_id=tenant.id)`, a default workspace, and an
   `OWNER`/`MEMBER` membership per policy; audit `sso_jit_provisioned`.
4. Validate `InResponseTo` against a persisted request id (Train C2) and
   `RelayState` against an allowlist before redirecting.

Train A ships the tenant binding and collision denial; Train C ships the replay
store. Both are required before per-tenant SSO is called complete.

### 6.4 Tenant status (A4)

`TenantMiddleware` resolves the tenant and rejects `status != "ACTIVE"` with
`403 {"code":"tenant_suspended"}`. `login` and `refresh` also check it, so a
token issued before suspension cannot refresh. Restore is an admin action with
an audit event. Test: suspend → login 403, refresh 403, existing access token
403; restore → login 200.

### 6.5 Staged RLS (A5)

Replace the v1 single migration `0074` with four stages. This incorporates the
`0054` incident: the live schema did not match the ORM model, and re-running a
blanket policy rewrite repeated the outage.

| Stage | Migration | Contents | Rollback |
|---|---|---|---|
| A5.1 | `0071_rls_classify.py` | Add nullable scope columns where missing; create indexes; emit a classification table (has scope / needs scope / scopeless) as a comment and a `pg_policies` audit query. No policy removal. | Drop columns/indexes. |
| A5.2 | `0072_rls_dual_write.py` | Application dual-writes `tenant_id`/`workspace_id` on the affected tables; backfill in batches; verification query counts unscoped rows. No enforcement. | Stop dual-write; columns remain. |
| A5.3 | `0073_rls_enforce.py` | Per-table policy replacement; remove `vaeloom_app` from broad grants only where a scope exists; keep `service_role`/`postgres` bypass; scopeless infrastructure stays service-only. | Restore prior policies (data-preserving). |
| A5.4 | `0074_rls_assert.py` | Assertions: no `vaeloom_app` policy on a tenant-bearing table is `USING (true)`; every `public` table has RLS + policy; `p_tenants_select` is scoped. | No-op (assertions only). |

Rules:

- The ORM model is not the database. Stage A5.1 reads `information_schema` and
  `pg_policies`, not `Base.metadata`.
- **No quarantine into invisibility.** A row that cannot be scoped stays
  readable by `service_role` and is listed in a report; the app role loses
  access to that table only after the call-site audit proves the app no longer
  needs it.
- `p_tenants_select` is already scoped; verify the live policy before changing
  it. If production differs from the repo, that is a drift finding.
- Marketplace listings/reviews remain public by design; document the reason in
  the migration.

### 6.6 Rate limiting (A6)

- Keep the outermost IP flood limiter (`RateLimitMiddleware`).
- Add `TenantRateLimitMiddleware` **before** `TenantMiddleware` in `add_middleware`
  order so it executes after Auth and Tenant.
- Bucket key `rl:{tenant_id}:{scope}` where scope is `user:{id}`, `ip:{addr}`,
  `api_key:{hash}`, or `tenant`.
- Tenant plan quota from `Tenant.plan`/entitlements; per-user bucket prevents one
  member exhausting the tenant.
- Headers: `X-RateLimit-Limit`, `Remaining`, `Reset`, `X-RateLimit-By`.
- Redis outage fails open with `rate_limit_degraded_total`; documented as an
  availability choice, not an isolation guarantee.

### 6.7 Allowlists (A7)

Before adding any public endpoint, add it to **both**:

- `apps/api/src/api/middleware/auth.py` `PUBLIC_PATHS`/`PUBLIC_PREFIXES`
- `apps/api/src/api/middleware/csrf.py` `SKIP_PATHS`/`SKIP_PREFIXES`

Keep `/auth/refresh` conditional (body credential only). Add a test per endpoint:
works without a CSRF token, rejects the wrong method, and does not bypass auth
where auth is required.

### 6.8 Role model (A8)

- One `Role` enum (`OWNER`, `ADMIN`, `MEMBER`, `VIEWER`), stored lowercase in
  the DB and compared case-insensitively through one helper.
- One `require_role(workspace_id, minimum)` dependency; routers stop hand-rolling
  membership checks.
- Migration normalizes existing `WorkspaceUser.role` values.
- Owner offboarding: transfer or delete requires step-up (Train C), reassigns
  owned workspaces, revokes sessions, audits.

---

## 7. Train B — authentication correctness (detail)

### 7.1 Verification email + enforcement (B1)

Add `email_service.send_verification_email(to, token, tenant_name)` using the
existing Resend → SMTP → dev-log fallback. Call it after the token is committed
in `signup` and `resend_verification`. Add `APP_BASE_URL` for absolute links.

Enforcement: `REQUIRE_EMAIL_VERIFICATION` (default `true` for new users,
`false` for accounts created before the cutover). Login returns
`403 {"code":"email_verification_required"}` with a resend hint. Sensitive
actions (password change, MFA disable, SSO config, key reveal) always require a
verified email. Do not fail signup if delivery fails; record
`auth_event(outcome=email_failed)` and return the same response (no
enumeration).

### 7.2 Session policy (B2)

`issue_token` reads `SessionPolicy` for the user's tenant:

- `max_concurrent_sessions` (default 5): count `ACTIVE` sessions inside the
  transaction; if at cap, revoke the oldest by `last_activity` and its family,
  or return `409 session_limit_reached` when `on_limit="deny"`.
- `session_timeout_minutes` (default 480): idle expiry from `last_activity`.
- Optional absolute timeout independent of activity.
- Use the existing `last_activity`, not a new `last_used_at`.

### 7.3 MFA lifecycle (B3)

- `users.mfa_failed_attempts`, `users.mfa_locked_until`: 5 failures → 15 min;
  reset on success; 423 on lock; audit.
- `POST /auth/mfa/disable` (step-up required), `POST /auth/mfa/recovery-codes/regenerate`
  (step-up required), and a re-enroll ceremony that invalidates the old secret
  only after the new code verifies.
- Recovery codes remain hashed and single-use; regeneration invalidates all old
  codes.

### 7.4 Auth events (B4)

`auth_events`: `id`, `tenant_id` (nullable for pre-auth), `user_id` (nullable),
`event_type`, `outcome`, `ip`, `user_agent`, `metadata` JSON, `created_at`.
Identifiers in metadata are HMACed with a server secret, never plaintext email
or token. Events: signup, tenant_provisioned, invitation_created/accepted,
login, login_failed, login_locked, mfa_challenge/success/failed/locked, email_verified,
verification_resent, password_reset_requested/completed, session_revoked,
sessions_revoked_others, sso_login, saml_login, sso_jit_provisioned, step_up,
risk_denied, passkey_registered/login, magic_link_requested/used,
tenant_suspended/restored, role_changed, ownership_transferred.

Retention: partition by month or delete in batches after
`audit_retention_days`; export CSV/JSON; no PII beyond HMAC identifiers.
`GET /auth/events` (self, paginated) and `GET /admin/auth-events` (tenant admin,
filters).

### 7.5 Password policy + HIBP (B5)

`PasswordPolicy` gains `require_lowercase` (default true) and
`hibp_check_enabled` (default true). One `validate_password(password, policy)`
is called by signup, reset, and change-password. HIBP uses
`https://api.pwnedpasswords.com/range/{sha1[:5]}`, compares suffixes
case-insensitively, times out at 2 s, and fails open with
`hibp_check_failed_total`. Never log or store plaintext. A HIBP hit returns
`422 {"code":"password_breached"}`.

---

## 8. Train C — enterprise identity depth (detail)

### 8.1 Per-tenant SSO (C1)

`tenant_sso_configs`: `tenant_id`, `provider` (`saml`/`oidc`), `enabled`,
`issuer`, `client_id`, `encrypted_client_secret`, `metadata_url`,
`idp_certificate` (encrypted), `domains` JSON, `config` JSON, unique
`(tenant_id, provider)`. Secrets use a **KEK/DEK envelope** (per-purpose key,
rotation, KMS seam) before storage. The env config remains the fallback for the
default tenant. Test connection never echoes secrets.

### 8.2 SAML replay (C2)

Persist `AuthnRequest` ID + `RelayState` in `saml_request_ids` (or a signed,
HttpOnly cookie if the gate prefers no table; pick one, do not leave it as
"or"). Require `InResponseTo` to match and be unused; delete on success; TTL 10
minutes. Allowlist post-login redirects; reject open-redirect payloads. Tests:
replay 401, unsigned 401, wrong audience 401, expired 401, domain mismatch 403.

### 8.3 SCIM Groups + lifecycle (C3)

`scim_groups`, `scim_group_members`; `/v2/Groups` CRUD; group→role mapping only
after the role model (Train A8) exists; deprovisioning revokes sessions, removes
memberships, and reassigns or blocks owned workspaces. Tenant isolation on every
query.

### 8.4 Passkeys (C4)

`webauthn` (py) ceremonies; `passkey_credentials` (`credential_id`, `public_key`,
`sign_count`, `transports`, `aaguid`, `user_id`, `tenant_id`, `name`,
`created_at`, `last_used_at`). Endpoints: register options/verify, authenticate
options/verify, list/delete. Challenge single-use, 5 min TTL, origin/RP ID
checked. Sign-count regression fails. `passkey_satisfies_mfa` is explicit tenant
policy; a passkey login for an `mfa_required` user still challenges unless the
policy says the passkey is a second factor.

### 8.5 Passwordless (C5)

`POST /auth/passwordless/request` (constant response, rate-limited),
`GET/POST /auth/passwordless/verify`; token hashed, 15 min, single use, bound to
tenant + email; successful use issues a session through `issue_login_response`
so MFA policy still applies. Replay 401.

### 8.6 Risk + step-up (C6)

`RiskEngine.evaluate(user, request, session_history)` returns
`{score, decision, reasons}`. Signals: new device hash (UA + accept-language +
coarse IP /24), no successful login in 30 days, ≥3 failures in 10 minutes,
tenant mismatch. Decisions: `allow`, `challenge_mfa`, `deny`. No GeoIP. Every
decision writes an auth event with reasons.

Step-up: `POST /auth/step-up` verifies MFA or passkey and returns a 5-minute JWT
with `scope="step_up"`, `sid`, `jti`. `require_step_up` checks scope, session,
and action. Sensitive routes declare it. The modal opens on
`403 {"code":"step_up_required"}` and retries once; cancel leaves no mutation.

### 8.7 Asymmetric signing (C7)

`TokenSigner` with `sign(claims) -> (token, kid)` and `public_jwks()`.

1. `PemKeySigner` — `JWT_PRIVATE_KEY_PEM`/`JWT_PUBLIC_KEY_PEM` (or paths),
   RS256/ES256, `JWT_KEY_ID`.
2. `HS256Signer` — legacy, allowed only during a bounded migration window with a
   sunset date; production startup warns and telemetry counts it.
3. `KMSKeySigner` seam — documented AWS/GCP adapter contract; not wired without
   credentials.

`GET /.well-known/jwks.json`; `kid` in the header; verifier accepts only
configured algorithms; two active public keys for rotation. Tests: sign/verify,
kid, rotation, `alg=none`, algorithm confusion.

**Decision conflict:** v1 kept HS256 as the indefinite default. The CEO review
rejects that. This plan makes asymmetric the default for new deployments and
keeps HS256 only for a bounded migration. This is a **TASTE DECISION** at the
gate because it changes deployment behavior.

### 8.8 BYOK hardening (C8)

Envelope key, per-tenant `allow_byok`, provider allowlist, audit row per use,
never return ciphertext or plaintext (hint + last4 only).

---

## 9. Train D — billing and packaging (detail)

### 9.1 Business decision first (gate)

The plan does **not** assume self-serve card billing or enterprise AR. The gate
must choose:

- **Self-serve:** Stripe Checkout/Billing is the source of truth; invoices are
  derived, never invented.
- **Enterprise AR:** a real invoice ledger with line items, tax, payment
  records, dunning, and reconciliation; payment is a recorded bank transfer or
  PO, not `"paid" if subscription active`.

Until the gate decides, Train D ships only D1 (remove the fictional `paid`
status) and stops.

### 9.2 Plans, entitlements, seats (D2)

`plan_catalog`: free/pro/enterprise with `features` and `limits` (`seats`,
`requests_per_minute`, `storage_mb`, `sso`, `scim`, `byok`,
`audit_retention_days`). `GET /billing/plans` public catalog,
`GET /billing/entitlements` tenant-scoped. `require_feature("sso")` returns
`403 {"code":"upgrade_required","feature":"sso"}` (wire body: §36.8 envelope). Seat cap enforced on
invitation creation and acceptance.

### 9.3 Invoices and PDF (D3/D4)

If AR: `invoices` + `invoice_line_items`; one invoice per tenant per period;
seats + metered usage + credits; deterministic local service; payment records
separate from status. PDF generated asynchronously, stored tenant-scoped, served
via signed URL; `GET /billing/invoices/{id}/download` authorizes by tenant, not
just user id; cross-tenant 404; `%PDF` check. Regeneration idempotent per period.

---

## 10. Train E — product surface (detail)

### 10.1 Progressive login (E1)

Order: tenant brand → configured SSO/passkey buttons → "Use password instead"
expander. If MFA is required, show the challenge before password entry. States:
unknown domain (neutral default), SSO misconfigured (503 with contact-admin),
locked (423 + retry time), MFA challenge (6-digit + recovery link). Loading:
skeleton for tenant context; disabled buttons with spinner. Empty: no SSO →
password form directly.

### 10.2 Trust badges (E2)

`TrustBadge` receives a fact + source endpoint. Allowed: "SSO enforced" (tenant
policy + config), "MFA required" (tenant policy), "Passkey available" (user has
≥1 credential), "Email verified" (user flag), "Sessions reviewed" (last event
< 30 days). Never render SOC2/ISO unless a live attestation endpoint returns it.
Unknown → render nothing.

### 10.3 Security settings (E3)

Cards: two-factor, passkeys, active sessions (current marker, device, IP, last
used, revoke), auth activity (paginated), trust badges. Destructive actions use
typed confirmation for "revoke all".

### 10.4 Step-up modal (E4)

Shows action name, requests 6-digit or passkey, posts `/auth/step-up`, retries
the original request once. Cancel → toast, no partial mutation.

### 10.5 Workspace demarcation (E5)

Tenant chip (name + plan), role badge (Owner/Admin/Member/Viewer), workspace
switcher grouped by tenant, "Managed by" marker. Mobile: chip collapses into the
top bar; switcher becomes a sheet. This depends on Train A's tenant context;
v1 scheduled the context after the UI, which was backwards.

### 10.6 Ownership transfer (E6)

`POST /organizations/{id}/transfer-ownership` requires step-up + typed workspace
name + target member; audit; no partial mutation; UI shows consequences.

### 10.7 Admin console (E7)

Members, SSO (test connection), security policy, auth events, plans,
invoices. Each section has loading/empty/error/permission states. Test
connection never echoes secrets.

### 10.8 Vanity login domain (E8)

`Tenant.domain` validated (DNS label, lowercase, unique), resolved from `Host`
(`X-Tenant` override only in dev). `GET /auth/tenant-context?domain=` is public
but returns only minimal branding and enabled methods for a **verified** domain;
unknown domain returns neutral defaults; rate-limited; no SSO provider
disclosure for unverified domains. DNS/TLS provisioning is a runbook item.

### 10.9 Accessibility

Keyboard expander, modal focus trap, Escape closes, `aria-live` errors, 4.5:1
badges, 44px targets, reduced motion.

---

## 11. Data model and migrations (staged)

| Migration | Train | Contents |
|---|---|---|
| `0071_rls_classify.py` | A5.1 | Nullable `tenant_id`/`workspace_id` additions, indexes, classification report; no policy removal. |
| `0072_rls_dual_write.py` | A5.2 | Backfill/verification support (no enforcement). |
| `0073_rls_enforce.py` | A5.3 | Per-table policy replacement; remove `vaeloom_app` broad grants where scoped; scopeless tables service-only. |
| `0074_rls_assert.py` | A5.4 | Assertions only: coverage, no tenant-bearing `USING (true)`, scoped `p_tenants_select`. |
| `0075_tenancy_provisioning.py` | A1/A2/A3 | `tenants.kind/status` if absent, invitation acceptance columns (reuse `organization_invitations`), `saml_request_ids`, `users.mfa_failed_attempts`, `users.mfa_locked_until`, `users.password_changed_at` if absent. |
| `0076_auth_events.py` | B4 | `auth_events` + retention index + RLS. |
| `0077_tenant_sso_configs.py` | C1 | `tenant_sso_configs`; envelope secret columns; RLS. |
| `0078_scim_groups.py` | C3 | `scim_groups`, `scim_group_members`; RLS; unique `(tenant_id, external_id)`. |
| `0079_passkeys_passwordless.py` | C4/C5 | `passkey_credentials`, `passwordless_tokens`; RLS. |
| `0080_billing_ledger.py` | D3 | `plan_catalog`, `invoices`, `invoice_line_items`, `payment_records`; RLS; only if the gate chooses AR. |

All migrations are PostgreSQL-only where DDL requires it and no-op on SQLite
(the existing pattern). `pnpm verify:pg` runs after each stage, not only at the
end.

---

## 12. Test strategy

### 12.1 Per-gap matrix (non-negotiable)

| Gap | Unit | Integration | RLS/PG | E2E | Abuse/negative |
|---|---|---|---|---|---|
| A1 signup tenant | slug/retry | two signups → two tenants | own-tenant only | invited signup | cross-tenant read 403 |
| A2 invites | token hash/expiry | create/accept/duplicate | tenant-scoped | invite → accept | cross-tenant invite 403/404 |
| A3 JIT | domain match | new user tenant/workspace | tenant-scoped | SSO login | collision 403, unsigned 401 |
| A4 tenant status | status gate | login/refresh 403 | — | suspend/restore | token after suspend 403 |
| A5 RLS | — | dual-write | per-table cross-tenant deny; unset GUC zero rows | — | no `vaing (true)` on tenant tables |
| A6 rate limit | bucket keys | A 429 / B 200 | — | — | Redis down fail-open metric |
| A7 allowlists | — | each public endpoint | — | — | wrong method/auth posture |
| A8 roles | enum normalize | require_role matrix | — | role badge | non-admin invite 403 |
| B1 verification | token single-use | email sent once; resend invalidates | — | verify → login | unverified login 403 |
| B2 sessions | cap/idle clock | six logins → five; deny 409 | — | — | old refresh 401 |
| B3 MFA lifecycle | lockout/recovery | disable/re-enroll | — | — | 5 failures 423 |
| B4 events | serialization/HMAC | every event type | tenant-scoped read | activity page | no plaintext |
| B5 password/HIBP | rule table | hit/timeout | — | — | breached 422 |
| C1 SSO configs | secret envelope | per-tenant login | tenant-scoped | two IdPs | secret never echoed |
| C2 replay | request id | replay 401 | — | — | unsigned 401 |
| C3 SCIM Groups | mapping | CRUD/membership | tenant isolation | — | non-admin 403 |
| C4 passkeys | challenge | sign-count regression | — | passkey login | replay 401 |
| C5 magic link | token | replay 401 | — | — | expired 401 |
| C6 risk/step-up | thresholds | deny/challenge | — | modal retry | step-up as access 401 |
| C7 signing | kid/rotation | RS256 verify | — | — | alg confusion 401 |
| D2 entitlements | catalog | typed 403 `upgrade_required` | tenant-scoped | — | seat 6/5 403 |
| D3 invoices | totals | reconcile | cross-tenant 404 | download `%PDF` | unpaid ≠ paid |
| E1-E8 UI | — | — | — | Playwright | permission denial |

### 12.2 Suites

- **Unit:** pure policy, token, invoice, risk, password, role, SCIM mapping.
- **Integration (SQLite + mock backend):** all service flows; email mocked.
- **RLS (PostgreSQL, `pnpm verify:pg`):** per-table cross-tenant deny; unset GUC
  reads zero rows; policy audit; rollback.
- **E2E (Playwright):** progressive login, step-up, transfer, demarcation,
  admin forms, mobile.
- **Live providers (`live_provider`, excluded):** signed SAML fixture, mock
  JWKS, staging email only; HIBP never called in CI.
- **Abuse:** tenant enumeration, credential stuffing, SSO config takeover,
  magic-link replay, passkey sign-count regression, SAML JIT domain bypass,
  open redirect, CSRF/auth allowlist bypass.

### 12.3 Honesty rules

Assert exact status codes. Security tests need negative controls. No mocks in
`module05/`. Never edit an expectation to make a test green. Do not claim a
full-suite number from a scoped run.

---

## 13. Rollout and rollback

Feature flags: `tenancy.provision_on_signup` (on for new users),
`auth.require_email_verification` (on for new users),
`auth.session_policy` (on), `auth.auth_events` (on), `tenancy.strict_rls`
(staged), `auth.passkeys`, `auth.passwordless`, `auth.risk`,
`auth.asymmetric_signing`, `billing.entitlements`, `billing.invoices` (off until
their trains).

Train A is a **stop-after gate**: apply migrations A5.1→A5.4 in staging, run
`pnpm verify:pg`, run the two-tenant canary, then production. Each RLS stage has
its own rollback. The downgrade must refuse if a scoped row cannot be
represented, naming the constraint and value (the existing harness contract).

Asymmetric signing rollout: publish JWKS alongside HS256, accept both, switch
issuance, remove HS256 after the token TTL. Production startup fails if an
asymmetric key is configured but invalid; HS256-only startup warns and is
counted.

---

## 14. Out of scope (explicit)

- **Compliance artifacts:** SOC 2 report, DPA, subprocessor list, data
  residency, penetration-test summary, uptime/support SLAs. The plan does not
  imply them; trust badges must not claim them.
- **Build-vs-buy execution:** WorkOS/Stytch/Descope/Clerk/Frontegg/Stripe
  evaluations are a gate input, not silently decided. If the gate chooses buy,
  Trains C/D shrink accordingly.
- **Real HSM hardware or cloud KMS credentials.** PEM signer + KMS seam only.
- **Real payment collection** until the billing model is chosen.
- **GeoIP/impossible-travel** risk signals.
- **Generic OIDC discovery** for arbitrary providers.
- **Mobile native passkeys** (web WebAuthn only).
- **A Redis Bloom filter on the revocation deny path.** Sound use is a negative
  pre-filter; resolve with the stakeholder, do not build as a gate.
- **Full SAML IdP conformance suites** (Okta/Azure/Ping certification).

---

## 15. What already exists (reuse map)

| Sub-problem | Existing code | Reuse? |
|---|---|---|
| Tenant provisioning | `services/tenant_provisioning.py` | Yes — wire to signup, do not rewrite |
| Invitations table | `organization_invitations`, `send_organization_invitation` | Yes — replace the fake workspace invite |
| Session columns | `AuthSession.last_activity/ip_address/user_agent` | Yes — do not add `last_used_at` |
| Reset revocation | `auth_service.py:1224-1231` | Yes — add regression test only |
| MFA | `totp_service`, `/auth/mfa/*`, `TwoFactorAuthCard` | Yes — add lifecycle |
| Revocation | Redis set + `revoked_user_cutoffs` | Yes — never replace with Bloom |
| Email | `email_service` Resend/SMTP/dev fallback | Yes — add verification helper |
| SAML/OIDC | `services/saml.py`, `services/sso.py` | Yes — tenant-aware |
| SCIM Users | `services/scim.py` | Yes — add Groups |
| RLS | `middleware/tenant.py`, `scoped_session`, 0047-0056 | Yes — stage, do not big-bang |
| Queue context | `workers/queue_worker.py` | Yes — generalise helper |
| BYOK | `provider_keys`, `provider_key_service` | Yes — envelope |
| Billing substrate | `subscriptions`, `billing_service`, billing page | Yes — fix status first |
| UI shell | `workspace/[workspaceId]/layout.tsx`, `StatusBadge` | Yes — add demarcation |
| PDF | `document_builder` Playwright | Yes — async, fallback |

---

## 16. Dream state delta

12-month ideal: a tenant admin can provision a tenant, verify a domain, configure
SSO and SCIM, enforce password/session/MFA/risk policy, see every auth event,
export audit evidence, manage plans/seats/invoices, and offboard cleanly. Every
tenant-bearing table is RLS-scoped with no runtime-role `USING (true)`; sessions
are device-aware; step-up protects destructive actions; passkeys and
passwordless coexist with password+MFA; signing keys rotate through KMS; the
workspace always shows the tenant and role in force.

This plan gets there in five gated trains. It does not pretend the whole journey
is one release.

---

## 17. Decision audit trail

| # | Phase | Decision | Classification | Principle | Rationale | Rejected |
|---|---|---|---|---|---|---|
| D-001 | Baseline | Verify code before trusting the inventory | Mechanical | P6 honesty | Inventory was stale in both directions | Trusting the inventory |
| D-002 | Baseline | Do not implement Bloom on the deny path | Challenge | P5 explicit | False positives revoke valid sessions; Redis is already O(1) | Bloom gate |
| D-003 | v1 | Keep HS256 as indefinite default | **Superseded** | — | CEO review: a warning is not a control; shared-secret blast radius remains | — |
| D-004 | v1 | Local invoice ledger before Stripe | **Superseded** | — | Billing model undecided; active ≠ paid is financial misrepresentation | — |
| D-005 | v1 | RLS is P0 and blocks tenancy work | **Accepted in priority, rejected in sequencing** | P2 blast radius | v1 scheduled the foundation last; v2 stages it first | Big-bang 0074 |
| D-006 | CEO | Delete G-02; add reset regression test | Mechanical | P6 honesty | Reset already revokes sessions + cutoff (`auth_service.py:1224-1231`) | Shipping a no-op P0 |
| D-007 | CEO | Add tenant provisioning on signup as Train A P0 | Mechanical | P2 blast radius | Shared `default` tenant makes every tenant feature a retrofit | Leaving signup unchanged |
| D-008 | CEO | Replace fake invites with real invitation records + acceptance | Mechanical | P2 blast radius | Cross-tenant membership vector + false success | Patching the response text |
| D-009 | CEO | Bind SAML/OIDC JIT to tenant + workspace | Mechanical | P2 blast radius | Orphan users + cross-tenant collision | Linking by email only |
| D-010 | CEO | Enforce email verification for new users, grandfather existing | Mechanical | P6 honesty | Sending without enforcement changes no security property | Sending only |
| D-011 | CEO | Split into five release trains with gates | Mechanical | P6 honesty / P2 | 25 gaps is 3-4 release trains, not one plan | One 10,000-line plan |
| D-012 | CEO | Replace 0074 with four staged RLS migrations | Mechanical | P2 blast radius | `0054` proved the ORM is not the live schema; blanket rewrite repeats the incident | Big-bang |
| D-013 | CEO | Split rate limiting; inner limiter after Tenant/Auth | Mechanical | P5 explicit | Outer limiter cannot see `tenant_id`/`user_id` | One limiter |
| D-014 | CEO | Make asymmetric signing the default for new deployments; bound HS256 | **TASTE DECISION** | P1 completeness | CEO: warning is not a control; migration window preserves compatibility | v1's indefinite HS256 |
| D-015 | CEO | Gate Train D on a self-serve vs enterprise-AR decision | **USER CHALLENGE** | P6 honesty | A local ledger without a billing model creates a second source of truth | Building both |
| D-016 | CEO | Evaluate build-vs-buy before Train C | **USER CHALLENGE** | P3 pragmatic | SSO/SCIM/passkeys are commodities; months of table stakes may not close a deal | Assuming build |
| D-017 | CEO | Use `last_activity`, not `last_used_at` | Mechanical | P4 no duplicates | Column already exists | Duplicate column |
| D-018 | CEO | No quarantine into invisibility in RLS | Mechanical | P2 blast radius | Invisible rows are data loss from the product's perspective | Quarantine |
| D-019 | CEO | Add every new public endpoint to both allowlists | Mechanical | P6 honesty | AGENTS.md invariant #4; otherwise 403 | Assuming middleware is permissive |
| D-020 | CEO | Auth events: HMAC identifiers, retention, export | Mechanical | P1 completeness | 25 event types at login volume without retention is a liability | Unbounded table |
| D-021 | CEO | Per-tenant SSO secrets require KEK/DEK before storage | Mechanical | P2 blast radius | One Fernet key would expose every tenant's IdP secrets and BYOK keys | Shared key |
| D-022 | CEO | Public tenant-context only for verified domains | Mechanical | P2 blast radius | Otherwise it is a tenant/SSO enumeration oracle | Open lookup |
| D-023 | CEO | Invoice PDF async + signed URL | Mechanical | P5 explicit | Chromium on the request path makes billing availability depend on a browser binary | Synchronous render |
| D-024 | CEO | One role enum + `require_role` dependency | Mechanical | P5 explicit | Case-inconsistent roles and hand-rolled checks are an authz bug farm | Per-router checks |
| D-025 | CEO | Compliance artifacts explicitly out of scope | Mechanical | P6 honesty | Do not imply enterprise readiness the artifacts do not support | Silent omission |
| D-026 | CEO | Keep all user-requested P2 features, sequenced in Train C/E | Mechanical | P1 completeness | User asked for passkeys, passwordless, risk, step-up, vanity, transfer; do not delete, defer with a train | Dropping them |

---

# PHASE 1 — CEO REVIEW ARTIFACTS

## 18. Premise challenge

| Premise | Verdict | Evidence / correction |
|---|---|---|
| P1: "The inventory is stale; code is ahead." | **Partially true; v1 was itself stale.** | Directionally right, but v1's own P0 (reset revocation) was already implemented, `p_tenants_select` was scoped, `last_activity` existed, and `require_special_chars` defaults False. v2 corrects all four. |
| P2: "Bloom must not gate revocation." | **Accept.** | False positives revoke valid sessions; negatives are certain; Redis is already O(1). Only sound use is a negative pre-filter. Resolve with the stakeholder; do not build. |
| P3: "HS256 must remain as fallback." | **Reject as stated.** | A warning is not a control. v2 makes asymmetric the default for new deployments and bounds HS256 to a migration window with a sunset. TASTE DECISION. |
| P4: "Local invoice ledger + PDF before Stripe." | **Reject until the billing model is stated.** | Active subscription is marked `paid` today (`billing_service.py:85`); a local ledger would formalize fiction. Train D is gated on self-serve vs AR. |
| P5: "RLS is P0 and blocks tenancy work." | **Accept priority; reject v1 sequencing and design.** | v1 put `0074` last. v2 stages RLS first, per table, with dual-write and live-schema reconciliation. |
| P6: "10,000-line scope is achievable as one plan." | **Reject.** | Five release trains, explicit gates, stop after Train A. |

Additional premises surfaced by the review and accepted:

- **ICP and buyer are unstated.** Gate must name one design partner/segment.
- **Build-vs-buy is unstated.** Gate must choose or explicitly fund build.
- **Compliance is unstated.** Explicitly out of scope, not implied.
- **Tenant model is unstated.** v2 chooses personal tenant per signup + invited
  organization membership; existing `default` users are legacy.

## 19. Existing-code leverage map

See §15. The short version: tenant provisioning, invitations, session columns,
reset revocation, MFA, revocation, email, SAML/OIDC, SCIM Users, RLS, queue
context, BYOK, billing substrate, UI shell, and PDF rendering all exist. The
plan wires and hardens them; it does not rebuild them. The only genuinely new
subsystems are auth events, per-tenant SSO configs, SCIM Groups, passkeys,
passwordless, risk/step-up, the invoice ledger, and the staged RLS columns.

## 20. Dream state diagram

```
CURRENT (v2 baseline)
  signup ──► shared "default" tenant ──► user
  invites ──► tenant-blind insert ──► fake success
  SAML JIT ──► user with no tenant
  email verification ──► token minted, never sent/enforced
  RLS ──► real GUCs, but scopeless tables + shared tenant
  rate limit ──► user/IP, outside tenant context
  billing ──► hardcoded prices, active = "paid", JSON stub

THIS PLAN (after Train A+B)
  signup ──► personal tenant + workspace + OWNER
  invites ──► record + email + acceptance + RBAC
  SSO JIT ──► tenant + workspace, collision denied
  verification ──► sent + enforced for new users
  RLS ──► classified, dual-written, enforced per table
  rate limit ──► IP outer + tenant/user inner
  auth events ──► identity-level, HMAC, retained
  sessions ──► cap/idle/absolute enforced

12-MONTH IDEAL
  tenant lifecycle: provision → verify domain → SSO/SCIM → audit/export →
  plans/seats/invoices → offboard
  every tenant table RLS-scoped, no runtime-role USING (true)
  passkeys + passwordless + risk + step-up
  asymmetric signing with KMS rotation
  workspace always shows tenant + role
```

## 21. Implementation alternatives (evaluated)

| Alternative | Effort | Risk | Pros | Cons | Decision |
|---|---|---|---|---|---|
| **A. One big plan (v1)** | XL | High | Everything visible | No gates; P0 last; partial delivery guaranteed | Rejected |
| **B. Five gated trains (v2)** | XL | Medium | Correct order; stop-after-A; reviewable | Longer calendar; requires discipline | **Chosen** |
| **C. P0-only plan, defer all enterprise depth** | M | Low | Fastest safety | User's explicit requirements dropped | Rejected (P1 completeness) |
| **D. Buy SSO/SCIM/passkeys (WorkOS/Stytch)** | S-M | Low-Med | Days not months; vendor compliance | Cost; data residency; integration risk | Gate input (D-016) |
| **E. Big-bang RLS 0074** | L | High | One migration | Repeats 0054 incident; invisible rows | Rejected |
| **F. Staged RLS (v2)** | L | Medium | Per-table rollback; live-schema reconciliation | More migrations | **Chosen** |
| **G. App-layer tenant guard only, no RLS** | M | High | Simple | Not defense in depth; violates requirement | Rejected |
| **H. HS256 indefinite** | S | High | No migration | Shared-secret blast radius | Rejected (D-014) |
| **I. Asymmetric default + bounded HS256** | M | Medium | Real control; rotation | Deployment work | **Chosen** |

## 22. Mode-specific analysis (SELECTIVE EXPANSION)

| Proposal | In blast radius? | < 1 day CC? | Decision | Principle |
|---|---|---|---|---|
| Tenant provisioning on signup | Yes | No (M) | **Accept — Train A P0** | P2 |
| Real invitations + acceptance | Yes | No (M) | **Accept — Train A P0** | P2 |
| SSO JIT tenant binding | Yes | No (S-M) | **Accept — Train A P0** | P2 |
| Tenant status gate | Yes | Yes (S) | **Accept — Train A** | P2 |
| Staged RLS | Yes | No (L) | **Accept — Train A** | P2 |
| Inner tenant rate limiter | Yes | No (M) | **Accept — Train A** | P2 |
| Allowlist entries | Yes | Yes (S) | **Accept — Train A** | P6 |
| Role enum + dependency | Yes | No (M) | **Accept — Train A** | P5 |
| Email verification enforcement | Yes | No (M) | **Accept — Train B** | P6 |
| Auth events + retention | Yes | No (M) | **Accept — Train B** | P1 |
| MFA lifecycle | Yes | No (M) | **Accept — Train B** | P1 |
| Per-tenant SSO | Yes | No (L) | **Accept — Train C** | P1 |
| SAML replay | Yes | Yes (S) | **Accept — Train C** | P2 |
| SCIM Groups | Yes | No (M) | **Accept — Train C** | P1 |
| Passkeys/passwordless | Yes | No (L) | **Accept — Train C** | P1 (user-requested) |
| Risk/step-up | Yes | No (L) | **Accept — Train C** | P1 (user-requested) |
| Asymmetric signing | Yes | No (M) | **Accept — Train C** (TASTE) | P1 |
| Billing ledger | Yes | No (L) | **Defer until model decision** | P3/P6 |
| Trust badges/vanity/transfer | Yes | No (M) | **Accept — Train E** | P1 (user-requested) |
| Compliance artifacts | Outside | — | **Defer — not code** | P3 |
| Bloom filter | Outside | — | **Challenge — do not build** | P5 |

## 23. Temporal interrogation

| Time | What must be true | Plan support |
|---|---|---|
| **HOUR 1** | A new signup gets a private tenant and can read only its own workspace. | A1 + A5.1; test `test_signup_creates_personal_tenant`. |
| **HOUR 2** | An admin invites a member; the target accepts; a cross-tenant invite is denied. | A2; tests for create/accept/deny. |
| **HOUR 4** | RLS stage A5.1/A5.2 applied; unscoped-row report is zero or explained. | Migration + backfill verification. |
| **HOUR 6** | A suspended tenant cannot login or refresh; audit shows suspend/restore. | A4 + B4. |
| **HOUR 12** | Email verification enforced for a new user; resend invalidates prior token. | B1. |
| **HOUR 24** | Session cap and idle timeout hold under concurrent logins. | B2. |
| **HOUR 48** | `pnpm verify:pg` green on the full chain; two-tenant canary clean. | A5.3/A5.4. |
| **DAY 7** | Auth events queryable; no plaintext identifiers. | B4. |
| **WEEK 3** | Per-tenant SSO with replay/unsigned/domain negatives. | C1/C2. |
| **WEEK 6** | Passkeys/passwordless/step-up with abuse tests. | C4/C5/C6. |
| **WEEK 10** | Billing model decided; invoice status truthful. | D1/D2/D3. |
| **WEEK 12** | Workspace demarcation, role badges, transfer, admin console. | E5/E6/E7. |

## 24. CEO review sections (full depth)

### Section 1 — Architecture Review

**1.1 (Critical) No tenant provisioning on the primary acquisition path.**
Signup writes every user into `Tenant.slug == "default"`. Fix: Train A1
provisioner. Rejected: patching RLS only.

**1.2 (Critical) Invite path is cross-tenant and fake.**
`workspaces.py:266-304` looks up any user, inserts membership without a tenant
check, swallows exceptions, and claims success. Fix: Train A2. Rejected:
changing the response string.

**1.3 (Critical) SSO/SAML JIT creates orphans.**
`auth.py:751-756` creates a `User` without `tenant_id`/workspace. Fix: Train A3.
Rejected: lazy tenant assignment on first request.

**1.4 (High) Rate limiter is outside tenant context.**
`main.py:409-416`; outer limiter cannot bucket by tenant. Fix: split limiter
(Train A6). Rejected: resolving JWT twice inside the limiter.

**1.5 (Medium) Auth policy is scattered.**
Password/session/MFA/risk logic spans `auth_service`, `totp_service`,
`tenant_settings`, and routers. Fix: a `PolicyEngine` seam in Train B, without a
new service. Rejected: microservice extraction.

**1.6 (High) RLS completion is a big-bang migration.**
v1's `0074` classifies, adds columns, backfills, enforces, and asserts in one
step. Fix: four stages (Train A5). Rejected: quarantine.

### Section 2 — Error & Rescue Map

| Failure | Detected by | Rescue | User sees | Gap? |
|---|---|---|---|---|
| Tenant slug collision | unique constraint | retry once with new suffix | none | No |
| Tenant create partial failure | transaction rollback | retry; no orphan user | 500 generic | No |
| Invitation email delivery fails | provider error | keep record, retry job | 202 "recorded, delivery pending" | **Yes (v1 claimed sent)** |
| Invitation expired/used | token check | prompt re-invite | 400 | No |
| Cross-tenant invite | tenant check | deny + audit | 403/404 | **Yes (v1 allowed)** |
| SAML unsigned | `require_signature` | deny | 401 | No |
| SAML replay | `InResponseTo` store | deny | 401 | **Yes** |
| SAML email collision | tenant check | deny + audit | 403 | **Yes (v1 orphaned)** |
| OIDC JWKS fetch fails | JWKS timeout | tokeninfo fallback | 401 if both fail | No |
| Email verification unenforced | login check | require verify | 403 + resend | **Yes** |
| Session cap race | transaction/row lock | evict oldest or 409 | 409 | **Yes** |
| Tenant suspended | middleware | deny + audit | 403 | **Yes** |
| RLS GUC unset | zero rows | fail closed | 403/empty | No (by design) |
| Redis outage (rate limit) | health/metric | fail open + metric | 200 | No (documented) |
| Redis outage (revocation) | DB fallback | DB truth | 401 if revoked | No |
| HIBP timeout | 2 s timeout | fail open + metric | password accepted | No (documented) |
| Invoice PDF render fails | Playwright error | async retry; signed URL deferred | 202/503 with retry | **Yes (v1 synchronous)** |
| SCIM token invalid | bearer check | deny | 401 | No |
| Passkey challenge expired | TTL | restart ceremony | 400 | No |
| Step-up token expired | scope check | re-prompt | 403 `step_up_required` | No |

Count: 20 paths mapped, 5 gaps (invitation delivery, cross-tenant invite, SAML
replay, SAML collision, verification enforcement, session race, tenant suspend,
invoice PDF). Correction: 8 gaps.

### Section 3 — Security & Threat Model

Assets: tenant data, sessions, IdP secrets, BYOK keys, audit evidence, invoices.
Trust boundaries: browser ↔ API, API ↔ IdP, API ↔ DB/Redis, tenant ↔ tenant,
worker ↔ DB, admin ↔ tenant.

| # | Threat | Severity | Current | Fix |
|---|---|---|---|---|
| 3.1 | Cross-tenant data via shared default tenant | Critical | Signup puts everyone in one tenant | A1 |
| 3.2 | Cross-tenant membership via invite | Critical | Tenant-blind insert | A2 |
| 3.3 | Account creation/replay via SAML JIT | Critical | No tenant, no `InResponseTo` | A3/C2 |
| 3.4 | Unverified email used for login | High | No enforcement | B1 |
| 3.5 | Suspended tenant keeps access | High | No tenant status gate | A4 |
| 3.6 | IdP/BYOK secret compromise | High | One Fernet key | C1/C8 |
| 3.7 | New endpoints 403 (allowlist drift) | High | Narrow lists | A7 |
| 3.8 | Tenant/SSO enumeration | Medium | No public context yet | E8 verified domains |
| 3.9 | No abuse-case suite | High | Feature tests only | §12.2 |
| 3.10 | HS256 shared-secret blast radius | High | HS256 default | C7 |

### Section 4 — Data Flow & Interaction Edge Cases

| # | Edge case | Handled? | Fix |
|---|---|---|---|
| 4.1 | Two signups same email domain, concurrent slug create | No | unique + retry |
| 4.2 | Invite existing user in another tenant | No | deny + acceptance |
| 4.3 | Invite non-existent email | No (fake success) | invitation record + same response |
| 4.4 | Duplicate accept | No | single-use token |
| 4.5 | SAML email collides with another tenant | No | 403 |
| 4.6 | OIDC email collides | No | same rule |
| 4.7 | Tenant suspended mid-session | No | middleware + refresh check |
| 4.8 | RLS GUC unset | Yes (zero rows) | keep |
| 4.9 | Six concurrent logins at cap 5 | No | transaction + oldest evict |
| 4.10 | Refresh token replay | Yes | family revocation |
| 4.11 | Reset while MFA challenge pending | Partial | revoke challenge/session |
| 4.12 | Verification token reuse | Yes (delete) | test |
| 4.13 | Redis failover during rate limit | Partial | fail-open metric |
| 4.14 | Duplicate invoice period | No | idempotency key |
| 4.15 | SCIM delete user owning workspaces | No | reassign/block |

15 mapped, 4 unhandled (4.1, 4.5/4.6, 4.7, 4.15).

### Section 5 — Code Quality Review

| # | Issue | Severity | Fix |
|---|---|---|---|
| 5.1 | Role casing (`lower()` write, `upper()` check) | High | A8 enum |
| 5.2 | Duplicated default-tenant lookup (auth_service + SSO) | Medium | A1 provisioner |
| 5.3 | Silent `except Exception: pass` around GUC/audit/invite | High | log + fail closed where security-relevant |
| 5.4 | `last_used_at` duplicates `last_activity` | Medium | use existing |
| 5.5 | `PasswordPolicy` unused | High | B5 |
| 5.6 | "Invites" endpoint does not invite | Critical | A2 |
| 5.7 | Billing hardcodes prices and paid status | High | D1/D3 |

### Section 6 — Test Review

| # | Gap | Severity | Fix |
|---|---|---|---|
| 6.1 | Scoped suite only; no full/PG/frontend | High | §12.2 |
| 6.2 | No signup tenant test | Critical | A1 |
| 6.3 | No cross-tenant invite negative | Critical | A2 |
| 6.4 | No SAML replay/JIT tenant test | Critical | A3/C2 |
| 6.5 | No verification send/enforcement test | High | B1 |
| 6.6 | No tenant status test | High | A4 |
| 6.7 | No rate-limit tenant isolation test | High | A6 |
| 6.8 | No session cap test | High | B2 |
| 6.9 | No auth-event tests | High | B4 |
| 6.10 | No abuse-case suite | High | §12.2 |
| 6.11 | No staged RLS rollback test | High | A5 |

### Section 7 — Performance Review

| # | Risk | Fix |
|---|---|---|
| 7.1 | Session count + oldest query per login | index `(user_id,status,last_activity)`; cap query |
| 7.2 | Auth-event write amplification | async sink/batch; monthly partition |
| 7.3 | RLS predicates on hot tables | index `tenant_id`/`workspace_id` before enforcement |
| 7.4 | Chromium PDF on request path | async + stored artifact |

### Section 8 — Observability & Debuggability Review

| # | Gap | Fix |
|---|---|---|
| 8.1 | No identity auth events | B4 |
| 8.2 | No HIBP/rate-limit/risk metrics | counters + logs |
| 8.3 | No audit export | B4 |
| 8.4 | No lockout/MFA spike alert | alert rules |
| 8.5 | No tenant provisioning trace | correlation id + event |
| 8.6 | No RLS denial counter | metric on zero-row/denied |

### Section 9 — Deployment & Rollout Review

| # | Risk | Fix |
|---|---|---|
| 9.1 | RLS scheduled last (v1) | Train A first |
| 9.2 | Big-bang RLS | four stages |
| 9.3 | HS256 indefinite | bounded migration |
| 9.4 | Email deliverability | SPF/DKIM/DMARC + bounce alerting |
| 9.5 | Flags default on/off ambiguous | explicit defaults per §13 |

### Section 10 — Long-Term Trajectory Review

| # | Debt | Reversibility |
|---|---|---|
| 10.1 | Build-vs-buy undecided | 3/5 |
| 10.2 | Second billing ledger if model wrong | 2/5 |
| 10.3 | Auth-event retention | 4/5 |
| 10.4 | Role model migration | 3/5 |
| 10.5 | Per-tenant secret rotation | 3/5 |
| 10.6 | Generic OIDC deferred | 4/5 |
| 10.7 | Compliance gaps | 2/5 |
| 10.8 | Mobile passkeys deferred | 4/5 |

Overall reversibility: **3/5** — the tenancy and RLS changes are structural; the
rest is flag-gated.

### Section 11 — Design & UX Review (UI scope detected)

| # | Issue | Severity | Fix |
|---|---|---|---|
| 11.1 | Progressive login states unspecified per tenant | High | E1 state table |
| 11.2 | Trust badges could imply unbacked compliance | High | E2 live-fact-only rule |
| 11.3 | Workspace demarcation depends on tenant context | High | Train A before E5 |
| 11.4 | Step-up modal retry/idempotency unspecified | Medium | E4 one-retry rule |
| 11.5 | Admin console loading/empty/error/permission states | Medium | E7 per-section states |

## 25. Dual-voice consensus table

```
CEO DUAL VOICES — CONSENSUS TABLE:
═══════════════════════════════════════════════════════════════
  Dimension                            Claude   Codex   Consensus
  ──────────────────────────────────── ──────── ─────── ─────────
  1. Premises valid?                    NO       N/A     N/A
  2. Right problem to solve?            NO       N/A     N/A
  3. Scope calibration correct?         NO       N/A     N/A
  4. Alternatives sufficiently explored?NO       N/A     N/A
  5. Competitive/market risks covered?  NO       N/A     N/A
  6. 6-month trajectory sound?          NO       N/A     N/A
═══════════════════════════════════════════════════════════════
CONFIRMED = both agree. Missing voice = N/A (not CONFIRMED).
Single critical finding from one voice is flagged regardless.
```

`[subagent-only]`: Codex is not installed. The Claude voice returned 27 findings
(5 critical, 12 high, 10 medium) and a RETHINK verdict. No Codex claims are
invented.

## 26. Error & Rescue Registry

| Method / path | Failure | Rescue | User message | Gap |
|---|---|---|---|---|
| `signup` | tenant create fails | rollback, retry | 500 generic | No |
| `signup` | email send fails | keep token, retry job | success + "check email" | No (after B1) |
| `login` | unverified email | resend link | 403 `email_verification_required` | **Yes** |
| `login` | locked | wait/unlock | 423 + retry time | No |
| `login` | tenant suspended | contact admin | 403 `tenant_suspended` | **Yes** |
| `refresh` | idle/absolute expired | re-login | 401 | **Yes** |
| `refresh` | reuse detected | revoke family | 401 | No |
| `mfa/verify` | 5 failures | lock 15 min | 423 | **Yes** |
| `mfa/disable` | no step-up | prompt step-up | 403 `step_up_required` | **Yes** |
| `invites` | cross-tenant target | deny + audit | 403/404 | **Yes** |
| `invites` | delivery fails | retry job | 202 pending | **Yes** |
| `saml/callback` | unsigned | deny | 401 | No |
| `saml/callback` | replay | deny | 401 | **Yes** |
| `saml/callback` | email collision | deny | 403 | **Yes** |
| `passkeys/*` | challenge expired | restart | 400 | No |
| `passwordless/verify` | replay | deny | 401 | No |
| `billing/invoices` | PDF fails | async retry | 202/503 | **Yes** |
| `scim/*` | bad token | deny | 401 | No |
| rate limit | Redis down | fail open + metric | 200 | No |
| HIBP | timeout | fail open + metric | accepted | No |

## 27. Failure Modes Registry

| ID | Failure mode | Severity | Blast radius | Detection | Mitigation | Test |
|---|---|---|---|---|---|---|
| F-01 | Shared default tenant | Critical | All users | code review | A1 | signup tenant test |
| F-02 | Cross-tenant invite | Critical | Two tenants | audit event | A2 | negative test |
| F-03 | SAML orphan/replay | Critical | Tenant boundary | auth event | A3/C2 | replay/unsigned |
| F-04 | Unverified login | High | Account takeover | auth event | B1 | unverified 403 |
| F-05 | Suspended tenant access | High | One tenant | middleware log | A4 | suspend/restore |
| F-06 | RLS big-bang outage | High | All tenants | `verify:pg` | staged A5 | per-stage rollback |
| F-07 | Secret compromise | High | All tenants | audit | C1/C8 envelope | secret never echoed |
| F-08 | Allowlist drift | High | New endpoints | 403 tests | A7 | per-endpoint |
| F-09 | Billing fiction | High | Finance | reconciliation | D1/D3 | unpaid ≠ paid |
| F-10 | Auth-event bloat | Medium | DB | retention job | B4 | retention test |
| F-11 | Rate-limit bypass | Medium | One tenant | 429 headers | A6 | A 429 / B 200 |
| F-12 | Invoice PDF outage | Medium | Billing | async job | D4 | fallback |

Critical gaps: F-01, F-02, F-03. All are Train A.

## 28. Scope expansion decisions

SELECTIVE EXPANSION, auto-decided per the override rules:

- **Accepted (in blast radius, P0/P1):** tenant provisioning, real invitations,
  JIT tenant binding, tenant status, staged RLS, inner rate limiter, allowlists,
  role enum, verification enforcement, auth events, MFA lifecycle.
- **Accepted (user-requested, sequenced):** per-tenant SSO, SAML replay, SCIM
  Groups, passkeys, passwordless, risk/step-up, asymmetric signing, trust
  badges, demarcation, transfer, vanity domains, admin console.
- **Deferred (outside or model-dependent):** billing ledger until model
  decision; compliance artifacts; KMS credentials; GeoIP; generic OIDC; mobile
  passkeys; Bloom.
- **Rejected (duplicates/no-ops):** G-02 reset revocation (already done);
  `last_used_at` duplicate; Bloom deny gate.

## 29. NOT in scope

1. SOC 2/DPA/subprocessors/residency/pen-test/SLA — business artifacts, not code.
2. Real payment collection until the billing model is chosen.
3. Real HSM/KMS credentials — seam only.
4. GeoIP/impossible travel.
5. Generic OIDC discovery.
6. Mobile native passkeys.
7. Bloom on the deny path.
8. Full SAML IdP certification suites.
9. Backfilling legacy `default`-tenant users automatically (dry-run + operator
   approval only).
10. Rewriting the monolith into services.

## 30. What already exists (executive view)

See §15 for the full map. The reuse decision is explicit: provisioner,
invitations, session columns, reset revocation, MFA, revocation, email,
SAML/OIDC, SCIM Users, RLS chain, queue context, BYOK, billing substrate, UI
shell, and PDF renderer are reused. New code is limited to the gaps in §3.

## 31. Dream state delta

The 12-month ideal in §16 is reachable through Trains A→E. The delta after this
plan's first gate (Train A) is: real tenants, real invitations, tenant-bound
SSO, tenant status, staged RLS, tenant rate limits, and allowlists. Enterprise
identity depth (C), billing (D), and product surface (E) remain, explicitly
sequenced rather than implied.

## 32. Completion summary

```
  +====================================================================+
  |            MEGA PLAN REVIEW — COMPLETION SUMMARY                   |
  +====================================================================+
  | Mode selected        | SELECTIVE EXPANSION                         |
  | System Audit         | 32 claims ledgered; 4 v1 claims retracted    |
  | Step 0               | RETHINK verdict; 5 release trains adopted   |
  | Section 1  (Arch)    | 6 issues found                              |
  | Section 2  (Errors)  | 20 paths mapped, 8 GAPS                     |
  | Section 3  (Security)| 10 issues found, 6 High severity            |
  | Section 4  (Data/UX) | 15 edge cases mapped, 4 unhandled           |
  | Section 5  (Quality) | 7 issues found                              |
  | Section 6  (Tests)   | Diagram produced, 11 gaps                   |
  | Section 7  (Perf)    | 4 issues found                              |
  | Section 8  (Observ)  | 6 gaps found                                |
  | Section 9  (Deploy)  | 5 risks flagged                             |
  | Section 10 (Future)  | Reversibility: 3/5, debt items: 8           |
  | Section 11 (Design)  | 5 issues                                    |
  +--------------------------------------------------------------------+
  | NOT in scope         | written (10 items)                          |
  | What already exists  | written                                     |
  | Dream state delta    | written                                     |
  | Error/rescue registry| 20 methods, 8 CRITICAL GAPS                 |
  | Failure modes        | 12 total, 3 CRITICAL GAPS                   |
  | TODOS.md updates     | 8 items proposed                            |
  | Scope proposals      | 9 proposed, 9 accepted (SEL)                |
  | CEO plan             | written                                     |
  | Outside voice        | subagent-only (Codex unavailable)           |
  | Lake Score           | 7/9 recommendations chose complete option   |
  | Diagrams produced    | architecture, dream-state, test matrix      |
  | Stale diagrams found | 0                                           |
  | Unresolved decisions | 2 (D-014, D-015/D-016)                      |
  +====================================================================+
```

## 33. TODOS.md updates (proposed)

1. **Tenant backfill dry-run** — list legacy `default` users and proposed
   tenants; operator-approved migration. (Train A follow-up.)
2. **Email deliverability** — SPF/DKIM/DMARC, bounce/complaint handling.
3. **Auth-event SIEM export** — CSV/JSON + retention alerting.
4. **Abuse-case suite** — credential stuffing, enumeration, SSO takeover.
5. **Compliance readiness** — SOC 2/DPA/subprocessors/residency/SLA.
6. **Build-vs-buy evaluation** — WorkOS/Stytch/Stripe Billing.
7. **Generic OIDC discovery**.
8. **Mobile native passkeys**.

## 34. Unresolved decisions queued for the Final Gate

| ID | Decision | Why it needs a human | Options |
|---|---|---|---|
| D-014 | Asymmetric signing default vs bounded HS256 | Changes deployment behavior and key management | A) asymmetric default + bounded HS256 (recommended); B) HS256 default + warning; C) dual-sign window |
| D-015 | Self-serve billing vs enterprise AR | Determines Train D entirely | A) self-serve Stripe; B) enterprise AR ledger; C) defer Train D |
| D-016 | Build vs buy SSO/SCIM/passkeys | Cost/time/compliance tradeoff | A) build; B) buy; C) hybrid |
| CH-01 | Bloom revocation requirement | The requirement is technically unsound as a deny gate | A) drop; B) negative pre-filter only; C) build as specified (not recommended) |
| CH-02 | ICP / design partner | The plan cannot prioritize without one | Gate answer required |
| CH-03 | Compliance scope | Enterprise deals may depend on it | Gate answer required |
| D-033 | Suspended-tenant owner export window | Legal/financial policy, not a UI detail | A) 30-day read-only export for owners/admins (recommended); B) full block; C) export on request |
| D-042 | `shadow-glow` on auth | Pure taste | A) keep one instance (recommended); B) remove all glow |
| D-049 | Organization noun in the public API | Public compatibility; extends D-032 | A) alias `/organizations` and deprecate (recommended); B) keep; C) hard rename |
| D-050 | SDK strategy | Publishing and support obligations; framed by D-016 | A) generate + publish TS, Python experimental (recommended); B) delete both; C) keep private |
| D-052 | Versioning cutover for the tenancy/error change | Consumer migration window | A) additive v1 + aliases (recommended); B) v2 now; C) no version bump |
| D-061 | Role-claim source for authorization | Decides A8 and every admin surface; token roles go stale, per-request lookup costs a query | A) per-request membership lookup (recommended); B) roles in the JWT; C) hybrid: JWT role hint + DB check on admin routes |

---

## 35. Phase 2 — Design review (autoplan)

> **Voice:** `[subagent-only]`. Codex CLI is not installed on this machine
> (`[codex-unavailable]`). The Claude design subagent ran independently, with no
> prior-phase context. Every finding below was re-verified against the repository
> before it was accepted; the claims that did not survive are recorded in §35.1.

### 35.0 Scope, classifier, system audit

| Item | Finding |
|---|---|
| Initial design completeness | **3/10** |
| Classifier | **HYBRID** — auth screens are a brand moment; workspace screens are APP UI |
| Aesthetic register | Calm, dense, dark-first; one accent; Space Grotesk display + Inter body (declared token system, not a fallback stack) |
| Design source of truth | `DESIGN.md` (root) + `docs/frontend/design-system.md` + `apps/web/src/styles/globals.css` |
| Root defect | The plan's only UI train (E) shipped after four backend trains. Trains A–C create user-visible error states (`tenant_suspended`, `email_verification_required`, `session_limit_reached`, `step_up_required`) with no designed surface. Design was sequenced behind the states it must explain. |

What the plan had before this phase: §10.1–10.9 named the flows; §24.11 listed
five one-line risks; Train E was "UI polish." There was no state table, no
error-code → surface map, no journey storyboard, no token contract, and no
breakpoint matrix. That is not a design plan; it is a list of screens.

A second structural fact matters: the workspace is **APP UI**, not a landing
page. Stacked cards are the failure mode here, not the default. Auth is the one
place where brand carries weight, and it currently carries it with unbacked
claims (see Pass 4).

### 35.1 Independent findings vs verification

| # | Finding | Verdict | Evidence |
|---|---|---|---|
| 1 | Login ships three unbacked capability pills | **Confirmed** | `apps/web/src/app/(auth)/login/page.tsx:215` — "Memory-first AI", "8 Smart Agents", "Enterprise Ready" |
| 2 | Login card uses `rounded-2xl` | **Confirmed** | `login/page.tsx:255` |
| 3 | `navigateAfterAuth` sends every user to `workspaces[0]` | **Confirmed** | `login/page.tsx:115-124` (the helper lives in the page, not `useAuth`) |
| 4 | Admin is an eight-section equal-weight scroll | **Corrected** | Today it is four sections — User Management, System Health, Audit Log, Quick Actions — all `text-xl` (`admin/page.tsx:214-303`). E7 takes it to eight. The risk is prospective, not current. |
| 5 | Modal already has focus trap, scroll lock, dialog semantics | **Confirmed** | `packages/ui-kit/src/components/Modal.tsx:26,44-47` |
| 6 | Panel is `rounded-lg`, Card is `rounded-xl` | **Confirmed** | `Panel.tsx:36`, `Card.tsx:31` |
| 7 | Radius tokens resolve to 8px card / 12px container | **Confirmed** | `globals.css:45-48` — `--radius-card: var(--radius-lg)`, `--radius-container: var(--radius-xl)` |
| 8 | Touch-target doc says 44 mobile / 36 desktop | **Confirmed** | `docs/frontend/design-system.md:174-175` |
| 9 | The ui-kit enforces 44px | **Corrected** | `MIN_TOUCH_TARGET` is `min-h-6 min-w-6` = **24px**, the WCAG 2.5.8 AA floor (`packages/ui-kit/src/components/layout/touchTarget.ts`). The 44/36 figure is a product target, not a kit guarantee. |
| 10 | Login OTP input lacks `inputMode`/`maxLength` | **Confirmed** | `login/page.tsx:264-272` — only `autoComplete="one-time-code"` |
| 11 | `text-2xs` is a phantom token | **Retracted** | It is implemented at `apps/web/tailwind.config.ts:267` (0.625rem / 10px) and used across ui-kit. It is absent from `globals.css`, which is where I first looked. |
| 12 | Decorative `animate-stagger` survives on auth | **Dropped** | No occurrence in `apps/web` or `packages/ui-kit`. `shadow-glow` does exist on the login logo (`login/page.tsx:194`). |
| 13 | Step-up has no recovery path | **Confirmed by plan read** | E4 specifies open on 403, one retry, cancel = no mutation; it does not specify wrong-code lock, expiry mid-request, or form preservation |
| 14 | Error codes have no surface map | **Confirmed by plan read** | Codes are introduced in A2/A4/B3/B4/B6/C1/C5 with no UI contract |
| 15 | Invitation `202` partial state has no UI | **Confirmed by plan read** | A2 defines `{"status":"recorded","delivery":"pending"}`; no row state, copy-link, or resend is specified |

Net: **29 of 31 independent findings confirmed**, one corrected in scale
(admin sections), one dropped (`animate-stagger`), one retracted (`text-2xs`),
plus four findings this verification added (9, 13, 14, 15).

### 35.2 Design litmus scorecard

| Litmus check | Claude subagent | Codex | Consensus |
|---|---|---|---|
| Brand/product unmistakable in first screen? | NO | N/A | **NO** — login brand is three unbacked pills |
| One strong visual anchor present? | NO | N/A | **NO** — admin/security are equal-weight stacks |
| Understandable by scanning headlines only? | NO | N/A | **NO** — eight peer headings once E7 lands |
| Each section has one job? | NO | N/A | **NO** — admin mixes users, health, audit, actions |
| Are cards actually necessary? | NO | N/A | **NO** — settings/activity/members are sections and tables |
| Does motion improve hierarchy or atmosphere? | NO | N/A | **NO** — no step-transition motion is specified |
| Would design feel premium with all decorative shadows removed? | NO | N/A | **NO** — no elevation discipline exists |

**Consensus table (design):**

| Issue | Claude | Codex | Consensus | Plan action |
|---|---|---|---|---|
| UI ships behind the states it explains | CRITICAL | N/A | **CONFIRMED** | D-027: UI slice per train |
| Login order leaks account existence | HIGH | N/A | **CONFIRMED** | D-028: identity-first state machine |
| Admin has no hierarchy | HIGH | N/A | **CONFIRMED** | D-029: sub-routes + secondary nav |
| Header has no room for tenant chrome | HIGH | N/A | **CONFIRMED** | D-030: one switcher control |
| No error-code → surface map | CRITICAL | N/A | **CONFIRMED** | §35.4 table is binding |
| Invitation partial state has no UI | HIGH | N/A | **CONFIRMED** | Three row states + copy/resend |
| Suspension is a wall with no door | CRITICAL | N/A | **CONFIRMED** | D-033: read-only export window |
| Ownership transfer has no screen | HIGH | N/A | **CONFIRMED** | Three-step flow in Train D |
| Step-up has no recovery path | HIGH | N/A | **CONFIRMED** | D-034: modal owns payload |
| Role badges reuse status colors | MEDIUM | N/A | **CONFIRMED** | `Badge variant="mono"` |
| Touch-target rule conflates AA with product target | MEDIUM | N/A | **CONFIRMED (new)** | D-040: 44/36 target, 24 floor |
| Unbacked trust pills | HIGH | N/A | **CONFIRMED** | D-037: remove in Train A |

No model disagreements (Codex unavailable). One **TASTE DECISION** (D-042,
`shadow-glow`), surfaced at the gate.

### 35.3 Pass 1 — Information architecture

**Score 3/10 → 9/10 after the fixes below.**

**Finding 1.1 [Critical] — UI is sequenced behind the states it must explain.**
Train A ships `tenant_suspended`; Train B ships `email_verification_required`,
`session_limit_reached`, and `423`; Train C ships `step_up_required`. None has a
designed branch. The plan says "each section has loading/empty/error states" but
never names what the user sees.

**Auto-decision D-027:** every train ships the UI for the codes it introduces.
Train E remains polish only. Binding amendment table in §35.14.

Auth hierarchy:

```
Host / login
└─ resolve tenant brand (verified domain only)
   ├─ no verified tenant → neutral Vaeloom shell
   └─ verified tenant    → tenant name + mark, SSO entry
      ├─ email → password
      │  ├─ mfa_required              → MFA step (same card, step 2)
      │  ├─ email_verification_required → verify screen (Train B)
      │  ├─ session_limit_reached     → session chooser (Train B)
      │  └─ tenant_suspended          → interstitial (Train A)
      └─ SSO → IdP → callback → workspace resolve
```

Workspace hierarchy:

```
/workspace/[workspaceId]
├─ TopNav: [tenant/workspace switcher] [search] [notifications] [theme] [avatar]
├─ Settings
│  ├─ /settings/security   posture → sessions → activity → trust badges
│  ├─ /settings/profile
│  └─ /settings/workspace  members → invitations → roles → ownership
└─ /admin (secondary nav, admin only)
   ├─ overview
   ├─ members
   ├─ sso
   ├─ policy
   ├─ auth-events
   └─ billing
```

**Finding 1.2 [High] — progressive login inverts the workable order.** You
cannot know MFA is required before identifying the user; showing MFA first leaks
account existence. **D-028:** host → tenant brand (verified only) → email →
password → MFA. SSO appears only when tenant context is known. The API's
`mfaRequired` stays post-credentials.

**Finding 1.3 [High] — admin becomes eight equal sections.** **D-029:** split
into sub-routes with one `PageHeader` and a secondary nav of links (not `Tabs` —
these are routes, not same-page panels). Quick Actions is deleted; its two real
actions move to the pages they belong to. User Management moves to
`/admin/members`; System Health to `/admin/overview`.

**Finding 1.4 [High] — the 56px header is already full.** At 375px TopNav holds
menu, title, search, bell, theme, avatar. **D-030:** one identity switcher control
anchored to the breadcrumb, showing tenant, plan, role, and grouped workspaces.
At 375 it collapses to mark + switcher + avatar; search becomes an icon opening
a sheet; bell and theme move into the switcher sheet. No four-chip row.

**Finding 1.5 [Medium] — the security page has no first action.** **D-031:**
posture summary first (MFA on/off, passkeys, last reviewed, open risks), then
active sessions, then recent activity, then trust badges.

### 35.4 Pass 2 — Interaction state coverage

**Score 2/10 → 9/10 after the tables below become binding.**

**Error-code → surface map** (every code this plan introduces):

| Code | Route | Headline | Body | Primary | Escape |
|---|---|---|---|---|---|
| `tenant_suspended` | app + login | "This workspace is suspended" | Tenant name, reason category (billing/security/owner), who to contact | Owners: "Open billing". Members: "Contact your admin" | Sign out |
| `email_verification_required` | login + sensitive actions | "Verify your email" | Masked email, resend cooldown, "check spam" hint | Resend email | Use another account |
| `session_limit_reached` | login | "Too many active sessions" | Two newest safe summaries (device, last active) | Sign out oldest | Sign out all |
| `step_up_required` | any mutation | "Confirm it's you" | Action name + reason; modal over intact form | Verify in modal | Cancel returns to form |
| `password_breached` | signup/reset/change | "Choose a different password" | Breach count bucket only, never the plaintext | New password | Generate suggestion |
| `429` | any | "Slow down" | Retry-after seconds, whether it is per-user or per-tenant | Wait | Contact admin if persistent |
| invite `403` wrong account | `/invite/[token]` | "This invitation is for another account" | Masked target email | Sign in with that account | Ask for a new invite |
| invite expired / used | `/invite/[token]` | Distinct headline per state | Inviter/org shown only for a valid token; invalid tokens leak nothing | Request new invitation | Back to sign in |
| invite `202` delivery pending | admin invite row | — (row state) | "Invitation recorded; email pending" | Copy link | Resend |
| delivery failed | admin invite row | — (row state) | Reason category, no provider internals | Retry | Copy link |

**Interaction state table** (what the user sees, not backend behavior):

| Feature | Loading | Empty | Error | Success | Partial |
|---|---|---|---|---|---|
| Login | Disabled submit + inline spinner | — | Field-level + form-level alert; no raw status codes | Step advance or workspace | Tenant resolved but SSO unavailable → password path with note |
| MFA step | Submit spinner, code retained | — | Wrong code, attempts left after 3rd; recovery toggle visible | Workspace | Recovery code accepted → prompt to re-enroll |
| Invite accept | Token preview skeleton | — | Distinct wrong-account / wrong-tenant / expired / used | Join + role badge | Preview valid, acceptance fails → token preserved, retry |
| Sessions | Row skeletons | "No other sessions" + explanation | Row-level retry | Row removed with toast + undo where safe | Revoke-all partial → count revoked, list survivors |
| Admin members | Table skeleton | "No members yet" + Invite CTA | Table-level retry | Row appears with invited/pending badge | Email pending → copy link |
| SSO config | Form skeleton | "No provider configured" + setup CTA | Field errors + test-connection result | Enabled with test-passed timestamp | Metadata saved, test not run → "Untested" badge |
| Auth events | Table skeleton | "No events in this period" + widen-range action | Retry | Newest-first list | Export queued → progress + download link |
| Billing/invoices | Plan skeleton | "No invoices yet" | Retry + support link | Status matches D-015 | Payment pending → explicit pending state |
| Ownership transfer | Target lookup spinner | — | Target not admin / not member / self | New role shown + sessions revoked | Step-up passed, write fails → retry without retyping |
| Step-up | Modal spinner | — | Wrong code + attempts; expiry → reopen once | Original action completes | Action rejected after step-up → reason shown, payload kept |

**Finding 2.4 [High] — invitation partial state.** Three row states: `sent`
(timestamp, resend disabled by cooldown), `pending` (copy link + resend),
`failed` (reason category + retry + copy link). The success toast is not the
record; the row is.

**Finding 2.5 [Medium] — empty/success copy is asserted, not written.** Binding
copy:

| Surface | Empty | Success |
|---|---|---|
| Sessions | "No other sessions. You're signed in here only." | "Signed out of 2 other devices." |
| Members | "No members yet. Invite the first one." | "Invitation recorded. Copy the link if email is delayed." |
| Auth events | "No events in this period. Widen the range." | "Export ready. Link expires in 15 minutes." |
| Invitations | "No pending invitations." | "Invitation sent to name@domain." |
| Trust badges | "No verified capabilities yet." | Badge appears only with a source endpoint |

### 35.5 Pass 3 — User journey and emotional arc

**Score 3/10 → 9/10 after the storyboard becomes binding.**

| # | Step | User does | User feels | Plan specifies |
|---|---|---|---|---|
| 1 | Cold landing | Opens login | Guarded, evaluating | Neutral shell, one primary action, no unbacked claims |
| 2 | Tenant recognition | Sees verified tenant name | Reassured | Tenant mark/name from verified domain only |
| 3 | Wrong password | Retries | Impatient | Inline error; attempts shown only after the 3rd failure |
| 4 | MFA | Opens authenticator | Anxious | Recovery switch visible before failure; no dead end |
| 5 | Lockout | Waits | Stranded | Countdown, recovery-code path, admin contact |
| 6 | Invite open | Clicks email link | Suspicious | Safe token preview: org, inviter, role, expiry |
| 7 | Invite accept | Signs in with right account | Belonging | Lands in workspace with role badge visible |
| 8 | Admin invites | Sends invitation | Uncertain | Row shows sent/pending/failed; copy link |
| 9 | Suspension | Owner sees block | Embarrassed | Interstitial names tenant, reason, billing action, export |
| 10 | SSO setup | Enables SAML | Cautious | Test connection, metadata copy, rollback |
| 11 | Ownership transfer | Starts transfer | Fear | Three steps: consequences → step-up → typed name |
| 12 | Step-up mid-task | Confirms identity | Interrupted | Modal states reason; returns to intact form |

Time horizons: **5 seconds** — is this the right tenant and a real product?
**5 minutes** — can I get into the workspace and do the one thing? **5 years** —
can I prove who did what, export it, and leave?

The emotional low points are 4, 5, 6, 9, 11. The plan previously hardened all
five without designing any of them.

### 35.6 Pass 4 — AI slop risk

**Score 4/10 → 9/10 after the fixes below.**

**Finding 4.1 [High] — unbacked capability pills.** `login/page.tsx:215` ships
"Memory-first AI", "8 Smart Agents", "Enterprise Ready." None is verifiable from
the product surface, and the plan forbids unbacked trust claims without
scheduling their removal. **D-037:** delete all three in Train A. Replace with
the product name and the sign-in form. If a supporting line is needed, use one
fact that is true *after* Train A ("Workspace-isolated memory") — not before.

**Finding 4.2 [Medium] — decorative glow.** `shadow-glow` on the login logo
(`login/page.tsx:194`) is the only decorative elevation in auth.
**TASTE DECISION D-042:** keep it as a single brand mark on auth; remove it from
every other surface. Gate can override.

**Finding 4.3 [Medium] — role badges reuse status colors.** `Badge` supports
`variant="mono"` (`Badge.tsx:4,26`). **D-038:** roles use `variant="mono"` with
`font-mono`; green/amber/blue are reserved for status and risk.

Blacklist audit: no purple gradient, no 3-column feature grid, no icon circles,
no centered-everything, no emoji, no colored left borders, no decorative blobs,
no generic hero copy. The only live offense is the unbacked pill row (4.1) and
one decorative glow (4.2). Cards are not used as page structure in the fixed
plan — settings are Panel sections and data is tables.

### 35.7 Pass 5 — Design system alignment

**Score 2/10 → 9/10 after the contract below.**

The plan never cited `DESIGN.md` or a token. Drift is already real:

- `DESIGN.md` §1.3: controls `rounded-lg` (8px); containers/panels/cards
  `rounded-xl` (12px).
- `Card` is `rounded-xl`; `Panel` is `rounded-lg`; `globals.css` maps
  `--radius-card` to 8px while `--radius-container` is 12px.
- Login card is `rounded-2xl` (16px), two steps off the documented container.

**Binding token contract:**

| Surface | Primitive | Radius | Type | Note |
|---|---|---|---|---|
| Auth card | `Card` or plain container | `rounded-2xl` **as documented exception** | `text-3xl font-display` | Keep 16px only here; record the exception in `DESIGN.md` |
| Settings section | `Panel` | `rounded-lg` | `text-xl font-display` header | Panel is a grouped sub-container |
| Marketing/plan card | `Card` | `rounded-xl` | `text-lg font-display` | Only where the card is the interaction |
| Table container | `Panel` | `rounded-lg` | — | No nested cards |
| Modal / step-up | `Modal` | `rounded-lg` | `text-lg font-display` title | Reuse as-is |
| Inputs / buttons | `Input` / `Button` | `rounded-lg` | `text-sm` | No per-page overrides |
| Status badge | `Badge` | `rounded-full` | `text-2xs` (10px) | `text-2xs` is real: `tailwind.config.ts:267` |
| Role badge | `Badge variant="mono"` | `rounded-full` | `text-2xs font-mono` | Hierarchy, not health |
| Trust badge | new `TrustBadge` | `rounded-md` | `text-2xs` | Icon + label + source tooltip |

**Finding 5.1 [High] — no design-system contract.** Fixed by the table. No new
icon set, no new type scale, no raw palette colors.

**Finding 5.2 [Medium] — role badge color semantics.** Fixed by D-038.

**Finding 5.3 [Medium] — blanket 44px contradicts the system.** Fixed in Pass 6:
44 mobile / 36 desktop is the product target; 24px is the WCAG 2.5.8 AA floor
that `MIN_TOUCH_TARGET` actually encodes.

New components are compositions, not a new vocabulary:

| Component | Composed from | Used by |
|---|---|---|
| `TrustBadge` | `Badge` + `Tooltip` | Security page; one on login only with verified tenant context |
| `StepUpDialog` | `Modal` + `Input` | Any `403 step_up_required` |
| `TenantSwitcher` | `Modal`/`Drawer` + list | TopNav |
| `PostureSummary` | `Panel` + `Badge` | Security page |
| `InvitationRow` | `Badge` + `Button` | Members/invitations |
| `AuthErrorSurface` | `EmptyState`/`ErrorState` | All auth codes |

### 35.8 Pass 6 — Responsive and accessibility

**Score 3/10 → 9/10 after the contracts below.**

**Breakpoint matrix:**

| Surface | 375 | 768 | 1024 | 1440 |
|---|---|---|---|---|
| Auth | Single column, `mx-4`, no SSO above email | Card `max-w-md` centered | Same, more vertical air | Same |
| TopNav | Mark + switcher + avatar; search icon | + notifications | + search field, theme | Full |
| Admin nav | Select menu | Wrapping link row | Horizontal secondary nav | Horizontal + sticky |
| Sessions | Stacked rows; revoke in overflow | Two-column metadata | Row table | Row table + filters |
| Tables | Card rows | Scrollable table | Table | Table + column controls |
| Step-up | Full-height sheet | Centered modal | Modal | Modal |

**Accessibility contract:**

- **Step transitions:** `aria-live="polite"` status region; focus moves to the
  first field of the new step; back/cancel restores focus to the trigger.
- **Progressive disclosure:** DOM order equals visual order. SSO never precedes
  the email field in the tab sequence; the expander is a real `<button>` with
  `aria-expanded` and `aria-controls`.
- **OTP:** `inputMode="numeric"`, `maxLength={6}` in OTP mode,
  `autoComplete="one-time-code"`, paste allowed. The recovery-code mode is an
  explicit switch that clears the field and removes the numeric constraints.
  Errors use `role="alert"`; the code itself is never read back by screen
  readers.
- **Modal/step-up:** reuse `useFocusTrap` + `lockScroll`; `role="dialog"`,
  `aria-modal="true"`, `aria-labelledby`; Escape closes; focus returns to the
  initiating control.
- **Touch targets:** 44px mobile / 36px desktop product target. Icon-only
  controls need padding to reach the target; `MIN_TOUCH_TARGET` (24px) is the
  AA floor, not the target. Do not cite it as compliance with 44px.
- **Contrast:** body text ≥ 4.5:1; muted text on `surface` and role chips must
  be measured, not assumed; focus ring 2px accent with offset.
- **Motion:** step transition 150ms opacity/translate; `prefers-reduced-motion`
  removes the transform; no stagger on auth.
- **Landmarks:** one `main`, labeled `nav`, one `h1` per page, no heading-level
  skips.

**Finding 6.1 [High] — no focus contract for step transitions.**
**Finding 6.2 [High] — progressive login's DOM order can fight its visual
order.** **Finding 6.3 [Medium] — OTP, sheet, contrast, motion named but
unspecified.** **Finding 6.4 [Medium, new] — the 44px rule is not enforced by the
kit.** All four are closed by the contract above.

### 35.9 Pass 7 — Unresolved design decisions

| Decision | Status | Resolution | If deferred |
|---|---|---|---|
| Noun model: tenant / organization / workspace | **Resolved D-032** | Tenant = billing and security boundary. Workspace = collaboration container inside a tenant. "Organization" is never user-visible; it survives only as an API alias. Every label uses this map. | Every invite/transfer string disagrees |
| Post-login destination | **Resolved D-036** | Last valid workspace (cookie) → workspace picker if multiple → personal workspace. Never `workspaces[0]` by array order. | Multi-tenant users land in the wrong tenant |
| Suspension read-only mode | **Resolved D-033 (gate-noted)** | Owners/admins get a 30-day read-only export path; members get the interstitial. Reason category shown, never internal billing detail. | Suspension is a wall with no door |
| Step-up declaration point | **Resolved D-034** | Server returns `403 step_up_required` with `required_scope`; a client interceptor opens the modal per action and owns the original payload. | Form state is lost; engineers invent retries |
| Error copy ownership | **Resolved D-041** | One module: `apps/web/src/lib/auth-errors.ts` maps code → headline/body/primary/escape. No per-component copy. | Every engineer invents toast text |
| Invitation token preview | **Resolved D-035** | Valid token: org, inviter, role, expiry. Invalid/expired/used: no org or inviter disclosed. | Phishing surface or unusable invite |
| Role vocabulary and casing | **Resolved D-044** | Server normalizes to `OWNER/ADMIN/MEMBER/VIEWER`; client renders labels only. No casing comparisons in UI. | Role checks disagree across surfaces |
| Tenant branding source | **Resolved D-043** | Verified domain only; no user-supplied logo until a moderation path exists. | Brand spoofing on login |
| Suspension illustration / brand mark | **Deferred** | Text + status icon from existing vocabulary; no custom art. | None — text is sufficient |
| Invoice PDF visual layout | **Deferred** | Blocked by D-015 billing model. | Train D cannot finish invoices |

### 35.10 NOT in scope

- Marketing site or landing-page redesign.
- Custom illustration system or mascot.
- Theme redesign (semantic tokens already exist for dark/light).
- Invoice PDF visual design — blocked by D-015.
- Native mobile apps.
- Localization/RTL — no i18n framework in scope.
- Email template builder; only the three transactional templates are designed.
- Command palette or global search redesign.
- Tenant logo upload and moderation (deferred; verified domain only).
- Density toggle / compact mode for admin tables.

### 35.11 What already exists

| Asset | Path | How the plan uses it |
|---|---|---|
| `Modal` | `packages/ui-kit/src/components/Modal.tsx` | Step-up, mobile switcher; focus trap + scroll lock + dialog semantics already implemented |
| `Card` | `.../Card.tsx` | Plan/marketing cards (`rounded-xl`) |
| `Panel` | `.../containers/Panel.tsx` | Settings sections, table containers (`rounded-lg`) |
| `Badge` | `.../Badge.tsx` | Status; `variant="mono"` for roles |
| `EmptyState` / `Skeleton` / `Spinner` | `.../EmptyState.tsx`, `Skeleton.tsx`, `Spinner.tsx` | Empty and loading states |
| `ConfirmationDialog` | `.../ConfirmationDialog.tsx` | Revoke-all, transfer confirmation |
| `Tabs` / `Switch` | `.../Tabs.tsx`, `Switch.tsx` | Same-page panels; policy toggles (links, not Tabs, for admin routes) |
| `useFocusTrap` / `lockScroll` | `.../layout/useFocusTrap.ts`, `scrollLock.ts` | Reused by step-up and sheet |
| `MIN_TOUCH_TARGET` | `.../layout/touchTarget.ts` | 24px AA floor; not the 44px target |
| `PageHeader` | `apps/web/src/components/shared/Page.tsx` | One per route |
| `StatusBadge` | app shared | Existing status vocabulary |
| `EnterpriseGated` | `apps/web/src/components/shared/EnterpriseGated.tsx` | Gate billing/admin/developer surfaces |
| `ActiveSessions` | `apps/web/src/components/profile/ActiveSessions.tsx` | Extend with limit copy and revoke-oldest |
| Route `loading.tsx` / `error.tsx` | `apps/web/src/app/workspace/**` | Do not invent parallel loading systems |
| `DESIGN.md` + `docs/frontend/design-system.md` | root / docs | Token, type, radius, touch rules |
| `text-2xs` | `apps/web/tailwind.config.ts:267` | 10px micro/badge text |

### 35.12 TODOS (design debt, appended to §33)

| # | What | Why | Pros | Cons | Context | Depends on |
|---|---|---|---|---|---|---|
| T-D1 | Suspension/lockout illustration | Text-only is functional but cold | Warmth at the lowest point | Custom art cost | Users see these once, at their worst moment | Brand direction |
| T-D2 | Tenant logo upload + moderation | Verified domains cover SSO, not self-serve branding | Familiar login | Abuse/moderation path | Needed only after self-serve enterprise | D-043 |
| T-D3 | Email template design system | Invites/verification are the first brand touch | Trust | Three templates now, more later | No MJML/design system exists | Invitation sender in A2 |
| T-D4 | Localization/RTL audit | Enterprise deals may require it | Market access | No i18n framework | Defer until a deal requires it | — |
| T-D5 | Invoice PDF layout | Cannot design before billing model | Finished artifact | Rework if D-015 changes | Blocked by D-015 | D-015 |
| T-D6 | Compact density for admin tables | Power users scan many rows | Efficiency | Two densities to test | After admin sub-routes land | D-029 |
| T-D7 | Tenant switcher command palette | Keyboard-first switching | Speed | Duplicates switcher | After switcher ships | D-030 |
| T-D8 | Motion study for step transitions | 150ms is a default, not a decision | Polish | Low value vs states | Train E | D-027 |

Auto-decision: all eight are deferred; none blocks a train. T-D5 is blocked by
the gate.

### 35.13 Implementation tasks

Synthesized from the findings above. JSONL artifact **not written**: `jq` is not
installed, and the skill forbids hand-rolled JSONL. Manual aggregation at the
gate; install `jq` to restore automation.

- [ ] **T1 (P1, human: ~3h / CC: ~25min)** — `auth-errors` — Build the error-code → surface map
  - Surfaced by: Pass 2 — every code has copy but no module
  - Files: `apps/web/src/lib/auth-errors.ts`, auth/workspace error surfaces, tests
  - Verify: unit test every code returns headline/body/primary/escape; no raw code rendered
- [ ] **T2 (P1, human: ~2h / CC: ~20min)** — Login — Reorder to identity-first; remove unbacked pills
  - Surfaced by: Pass 1 finding 1.2, Pass 4 finding 4.1
  - Files: `apps/web/src/app/(auth)/login/page.tsx`
  - Verify: keyboard order = email before SSO; no "Enterprise Ready"/"8 Smart Agents"/"Memory-first AI"
- [ ] **T3 (P1, human: ~4h / CC: ~35min)** — Suspension — Ship interstitial in Train A
  - Surfaced by: Pass 3 step 9, D-033
  - Files: new `app/(auth)/suspended/page.tsx`, `auth-errors.ts`, API reason payload
  - Verify: suspended owner sees billing + export; member sees contact; refresh path shows same
- [ ] **T4 (P1, human: ~5h / CC: ~40min)** — Invites — Token preview + four denial states + row states
  - Surfaced by: Pass 2 finding 2.4, Pass 7 D-035
  - Files: `app/invite/[token]/page.tsx`, members/invitations components, API preview endpoint
  - Verify: wrong account, wrong tenant, expired, used each distinct; valid preview shows org/inviter/role/expiry
- [ ] **T5 (P1, human: ~4h / CC: ~30min)** — Step-up — Modal owns payload, reason, recovery
  - Surfaced by: Pass 3 step 12, D-034
  - Files: `StepUpDialog` (Modal composition), API client interceptor, mutation call sites
  - Verify: cancel leaves no mutation; wrong code retains form; expiry reopens once; focus returns
- [ ] **T6 (P1, human: ~2h / CC: ~15min)** — MFA — OTP/recovery input contract
  - Surfaced by: Pass 6 finding 6.3
  - Files: `login/page.tsx`, security settings MFA card
  - Verify: numeric keypad, maxLength 6, paste, recovery toggle clears; `role="alert"`
- [ ] **T7 (P1, human: ~3h / CC: ~25min)** — Sessions — 409 chooser + lockout countdown
  - Surfaced by: Pass 2 error map, Pass 3 steps 4-5
  - Files: login session chooser, `ActiveSessions`, lockout surface
  - Verify: 409 lists safe summaries and revokes oldest; 423 shows countdown + recovery + admin contact
- [ ] **T8 (P2, human: ~6h / CC: ~45min)** — Admin — Sub-routes + secondary nav + one PageHeader
  - Surfaced by: Pass 1 finding 1.3, D-029
  - Files: `app/workspace/[workspaceId]/admin/**`
  - Verify: each route has one job; no eight-section scroll; deep links work
- [ ] **T9 (P2, human: ~5h / CC: ~40min)** — Shell — Tenant/workspace switcher + role badge
  - Surfaced by: Pass 1 finding 1.4, D-030, D-038
  - Files: `TopNav.tsx`, workspace layout, `Badge variant="mono"`
  - Verify: 375 shows mark + switcher + avatar; role reads as hierarchy; switch preserves route where valid
- [ ] **T10 (P2, human: ~3h / CC: ~25min)** — Security — Posture summary + trust badges
  - Surfaced by: Pass 1 finding 1.5, Pass 5
  - Files: `settings/security/page.tsx`, `TrustBadge`, source endpoints
  - Verify: every badge has a real source; no badge without evidence; posture first
- [ ] **T11 (P2, human: ~4h / CC: ~30min)** — Responsive/a11y — Breakpoint matrix + touch targets
  - Surfaced by: Pass 6 findings 6.1-6.4
  - Files: auth, TopNav, admin nav, sessions
  - Verify: 375/768/1024 checks; tab order; 44/36 targets; reduced motion
- [ ] **T12 (P3, human: ~2h / CC: ~15min)** — Polish — Motion + elevation pass in Train E
  - Surfaced by: Pass 4 finding 4.2, T-D8
  - Files: auth brand mark, step transitions
  - Verify: one glow instance; no decorative shadows elsewhere; reduced motion respected

### 35.14 Binding amendments to Trains A–E

This is the design phase's structural fix: UI is no longer a single train.

| Train | UI slices added (binding) | Gate addition |
|---|---|---|
| **A** — tenancy | Suspension interstitial; invite preview + four denial states + row states; tenant/workspace switcher (read-only); remove unbacked login pills; signup tenant naming | Every new 4xx code has a surface and a keyboard path |
| **B** — verification/sessions/policy | Verify screen; 409 session chooser; 423 countdown + recovery; auth events page; invitation resend | States tested at 375 and 1440; no raw codes rendered |
| **C** — SSO/signing | Step-up modal; passkey enrollment; trust badges with sources; MFA recovery mode | Modal preserves payload; focus returns to trigger |
| **D** — billing/RBAC | Billing screens and invoice states per D-015; role management with mono badges; transfer three-step flow | Money states match the chosen billing model exactly |
| **E** — polish | Admin sub-route IA, density, motion, elevation, copy sweep | No new capability; regression-only |

Train E is explicitly **not** where states debut. A train cannot ship a code
without its surface.

### 35.15 Design scorecard and completion summary

| Pass | Before | After |
|---|---|---|
| 1. Information architecture | 3/10 | 9/10 |
| 2. Interaction states | 2/10 | 9/10 |
| 3. User journey | 3/10 | 9/10 |
| 4. AI slop | 4/10 | 9/10 |
| 5. Design system | 2/10 | 9/10 |
| 6. Responsive/a11y | 3/10 | 9/10 |
| 7. Unresolved decisions | 8 open | 6 resolved, 2 deferred |
| **Overall** | **3/10** | **9/10** |

```
+====================================================================+
|         DESIGN PLAN REVIEW — COMPLETION SUMMARY                    |
+====================================================================+
| System Audit         | DESIGN.md + design-system.md; HYBRID scope  |
| Step 0               | 3/10; UI states absent from Trains A-C      |
| Pass 1  (Info Arch)  | 3/10 -> 9/10 after fixes                    |
| Pass 2  (States)     | 2/10 -> 9/10 after fixes                    |
| Pass 3  (Journey)    | 3/10 -> 9/10 after fixes                    |
| Pass 4  (AI Slop)    | 4/10 -> 9/10 after fixes                    |
| Pass 5  (Design Sys) | 2/10 -> 9/10 after fixes                    |
| Pass 6  (Responsive) | 3/10 -> 9/10 after fixes                    |
| Pass 7  (Decisions)  | 6 resolved, 2 deferred                      |
+--------------------------------------------------------------------+
| NOT in scope         | written (10 items)                          |
| What already exists  | written (17 assets)                         |
| TODOS.md updates     | 8 items proposed, all deferred              |
| Approved Mockups     | 0 generated (none required)                  |
| Decisions made       | 19 added to plan (D-027..D-045)             |
| Decisions deferred   | 2 (suspension art, invoice layout)          |
| Overall design score | 3/10 -> 9/10                                |
+====================================================================+
```

### 35.16 Decision audit trail (design)

| # | Phase | Decision | Classification | Principle | Rationale | Rejected |
|---|---|---|---|---|---|---|
| D-027 | Design | UI slice ships with every train | Mechanical | P5 explicit | A code without a surface is an unfinished feature | E-only UI |
| D-028 | Design | Identity-first login; MFA after credentials | Challenge | P1 completeness | MFA-before-password leaks account existence | MFA first |
| D-029 | Design | Admin becomes sub-routes with secondary nav | Mechanical | P5 explicit | One job per section | Eight-section scroll |
| D-030 | Design | One identity switcher control | Mechanical | P5 explicit | Header budget is fixed at 56px | Four chips |
| D-031 | Design | Security leads with posture summary | Mechanical | P1 completeness | First question is "am I protected?" | Five equal cards |
| D-032 | Design | Tenant/workspace noun model; organization hidden | Challenge | P5 explicit | Every label and transfer string depends on it | Keep synonyms |
| D-033 | Design | Suspended owners get 30-day read-only export | Challenge | P1 completeness | A wall with no door blocks payment and export | Full block |
| D-034 | Design | Step-up is declared by the server, owned by the client | Mechanical | P5 explicit | Preserves payload and reason | Route-level guess |
| D-035 | Design | Invite preview only for a valid token | Mechanical | P1 completeness | Trust without leaking org on invalid tokens | Hide everything |
| D-036 | Design | Post-login: last workspace → picker → personal | Mechanical | P1 completeness | Array order is not intent | `workspaces[0]` |
| D-037 | Design | Remove unbacked capability pills | Mechanical | P6 honesty | Claims must be sourced | Keep marketing copy |
| D-038 | Design | Role badges use mono, not status colors | Mechanical | P6 honesty | Green member reads as health | success/info |
| D-039 | Design | Radius contract per surface; auth card exception documented | Mechanical | P5 explicit | Drift is already three radii | One radius everywhere |
| D-040 | Design | 44/36 product target; 24px AA floor | Mechanical | P1 completeness | The kit enforces 24, not 44 | Call 24 compliant |
| D-041 | Design | Single error-copy module | Mechanical | P5 explicit | Prevents copy drift | Per-component copy |
| D-042 | Design | Keep one `shadow-glow` on auth only | **TASTE** | P5 explicit | Brand mark, single instance | Remove all glow |
| D-043 | Design | Verified-domain branding only | Challenge | P1 completeness | Prevents login brand spoofing | Self-serve logo |
| D-044 | Design | Server normalizes roles; UI renders labels | Mechanical | P5 explicit | `WorkspaceUser.role` casing is already inconsistent | Client comparisons |
| D-045 | Design | No new icon set or type scale | Mechanical | P5 explicit | Reuse the existing vocabulary | Custom icons |

### 35.17 Claims ledger extension (L-33…L-41)

These rows are inserted into §2. They are design facts, verified by reading code
in this session.

| # | Claim | Mark | Evidence |
|---|---|---|---|
| L-33 | Login ships three unbacked capability pills | V | `login/page.tsx:215` |
| L-34 | Post-login destination is `workspaces[0]` | V | `login/page.tsx:115-124` |
| L-35 | Login OTP input has no `inputMode`/`maxLength` | V | `login/page.tsx:264-272` |
| L-36 | Radius drift exists across auth card, Panel, Card, tokens | V | `DESIGN.md:24-26`; `Panel.tsx:36`; `Card.tsx:31`; `globals.css:45-48`; `login/page.tsx:255` |
| L-37 | `text-2xs` is implemented in Tailwind (10px) | V | `apps/web/tailwind.config.ts:267`; used in ui-kit |
| L-38 | The ui-kit touch floor is 24px, not 44px | V | `touchTarget.ts`; `docs/frontend/design-system.md:174-175` |
| L-39 | `Modal` already provides trap/scroll-lock/dialog semantics | V | `Modal.tsx:26,44-47` |
| L-40 | Admin currently has four `text-xl` sections | V | `admin/page.tsx:214-303` |
| L-41 | No `animate-stagger` exists; `shadow-glow` does on auth | V | repo grep; `login/page.tsx:194` |

### 35.18 Items surfaced at the Final Gate

| Item | Default if not overridden | Why the human may want to decide |
|---|---|---|
| D-033 suspension read-only window | 30 days for owners/admins | Legal/financial policy, not a UI detail |
| D-042 `shadow-glow` on auth | Keep one instance | Pure taste |
| D-015 invoice layout | Deferred until billing model chosen | Design cannot precede the model |

---

## 36. Phase 2.5 — DX review (autoplan)

> **Voice:** `[subagent-only]`. Codex CLI is not installed on this machine
> (`[codex-unavailable]`). The Claude DX subagent ran independently, with no
> prior-phase review context. Every P0 claim below was re-verified against the
> repository in this session; findings that were not re-executed are marked `S`
> and carry the subagent's `file:line` evidence.
>
> **Mode:** DX POLISH. The product scope is right; the developer touchpoints are
> not. The review asks whether an enterprise platform engineer can evaluate,
> integrate, debug, and upgrade Modules 01–02 without reading source.

### 36.1 What was reviewed and re-verified

The reviewer read `README.md`, `sdk/typescript`, `sdk/python`, the auth,
workspace, SCIM and billing routers, the schemas, `docs/`, and both committed
OpenAPI files. It then ran the eight DX passes against the plan.

| # | Claim | Mark | Evidence |
|---|---|---|---|
| 1 | Every mutating request is CSRF-challenged; the only skip prefix is `/scim` | V | `apps/api/src/api/middleware/csrf.py:66,139-156` |
| 2 | API-key writes still require CSRF; a test pins that behaviour | V | `apps/api/tests/middleware/test_csrf.py:71` |
| 3 | Auth never falls back to the session cookie when a Bearer header is present, so a CSRF exemption for explicit credentials is safe | V | `apps/api/src/api/middleware/auth.py:154-161`; middleware order `main.py:396-398` (CSRF runs before Auth) |
| 4 | Both shipped SDKs issue writes without a CSRF token, so their write methods 403 against a default server | V | `sdk/typescript/src/client.ts:56-69`; `sdk/python/src/vaeloom/client.py:37-40` |
| 5 | Runtime `error.code` is the integer HTTP status; the envelope is `application/problem+json` | V | `apps/api/src/api/middleware/exception_handler.py:20,53` |
| 6 | Request ids exist in response headers, not in the error body | V | `apps/api/src/api/infrastructure/logging.py:137-143`; body only in debug at `exception_handler.py:171-177` |
| 7 | The committed spec is 296 paths / 364 operations, while docs quote four other counts | V | `rg -c` on `specs/api/openapi.yaml`; `README.md:16,46,57,121`; `docs/API_REFERENCE.md:6`; `CHANGELOG.md:13-14` |
| 8 | Billing, SCIM, audit, IAM and admin are 404 locally because enterprise routes default off | V | `apps/api/src/api/config.py:206`; `apps/api/src/api/main.py:558-571` |
| 9 | All nine enterprise documents linked from the enterprise index are absent | V | `docs/enterprise/README.md:29-39`; nine `Test-Path` checks all false |
| 10 | The TypeScript SDK is `private: true` at `0.1.0` | V | `sdk/typescript/package.json:2-4` |
| 11 | TypeScript SDK types are camelCase; no interceptor transforms response keys | V | `sdk/typescript/src/types.ts:20-32`; `client.ts:31-37` |
| 12 | `searchMemories` sends `{query, filters, limit, offset, minScore}` to a server model that expects `{query, top_k, threshold, type, tags, workspace_id}`; extras are ignored | V | `client.ts:66-69`; `apps/api/src/api/schemas/memory.py:169-184` |
| 13 | The Python SDK expects `{data, meta}`, but memory list returns `{memories, total, page, page_size}` | V | `sdk/python/src/vaeloom/models.py:60-70`; `apps/api/src/api/routers/memory.py:135-140` |
| 14 | Idempotency covers only consent, GDPR delete and approvals | V | `apps/api/src/api/middleware/idempotency.py:48-59` |
| 15 | `/api/v1/organizations` is still mounted, so "organization" remains a public API noun | V | `apps/api/src/api/main.py:549` |
| 16 | Setup docs instruct `cp .env.example .env` although settings never read `.env`, and verify `/v1/health`, which is mounted at `/health` | V | `docs/developer-experience/Setup.md:18,27,111`; `config.py:276`; `main.py:510` |
| 17 | No CLI package exists; `docs/developer-experience/CLI.md` documents a tool that is not in the repo | V | repo search; `docs/developer-experience/CLI.md:23-31` |
| 18 | Before A0 was inserted, the plan contained no SDK or OpenAPI workstream | V | repo grep of the plan returned no `SDK`/`OpenAPI` match |

The subagent produced **43 findings: 9 critical, 22 high, 12 medium**. The six
P0 blockers (rows 1–9 above) were independently re-verified. The remaining
findings are cited but were not re-executed in this session. No live SSO, SCIM
or passkey flow was run because none is implemented yet.

### 36.2 Dual-voice consensus

There is one voice. A consensus table would be fabricated, so every row is
`N/A`.

| Dimension | Codex | Claude subagent | Consensus |
|---|---|---|---|
| Getting started | — | 4/10 | N/A (`[codex-unavailable]`) |
| API/CLI/SDK design | — | 3/10 | N/A |
| Errors & debugging | — | 3/10 | N/A |
| Documentation | — | 2/10 | N/A |
| Upgrade & migration | — | 2/10 | N/A |
| Developer environment | — | 5/10 | N/A |
| Community & ecosystem | — | 2/10 | N/A |
| DX measurement | — | 1/10 | N/A |

No model disagreement is claimed. The six critical findings are single-voice
and are flagged regardless, per the phase rule.

### 36.3 Persona and empathy narrative

**Priya Raman, 34 — Staff Platform Engineer at a 900-person fintech.** She owns
Okta, Azure AD, SCIM provisioning and the security review that gates vendor
adoption. Her job is to make Vaeloom pass an enterprise pilot in two weeks, then
hand a working integration to forty backend engineers. She reads OpenAPI, writes
Terraform, and opens a support ticket with the exact request id when an error
body does not tell her what to do.

Secondary persona: **Marcus, backend contractor.** He wants a bearer token and a
`curl` that creates a workspace. He is the one who discovers the CSRF wall.

First ten minutes, first person:

- **0:00** — The README is honest: bare `pnpm dev` is disabled; Pydantic does not
  read `.env`. I trust this repo more than most.
- **0:02** — `pnpm install` finishes; the API boots on `:8000` with the five
  exported variables.
- **0:04** — `POST /api/v1/auth/signup` returns 201 with an `access_token`;
  `GET /api/v1/auth/me` returns 200. The first authenticated read took four
  minutes. This is the good part.
- **0:05** — `POST /api/v1/workspaces` with `Authorization: Bearer …` returns
  **403**: "CSRF token missing — GET /csrf-token then send X-CSRF-Token header +
  csrf_token cookie." I am a server-side integrator. I do not have a cookie jar.
- **0:08** — I search the docs for CSRF. `API_REFERENCE.md:23` mentions
  `/csrf-token` only in a public-path list. `API-Examples.md:17` shows
  `POST /v1/auth/signup` — missing `/api`, no CSRF. `Setup.md:27` tells me to
  verify `/v1/health`, which also does not exist. I stop trusting the docs.
- **0:10** — I try to answer the actual enterprise question: "Does Vaeloom
  support Okta?" `docs/enterprise/README.md` links nine documents; every one is
  a 404. `docs/backend/Authentication.md` covers email/password and generic
  OAuth, with no per-tenant SSO, SAML metadata, SCIM token or group mapping.

The review in one scene: **the first read works, the first write fails, and the
enterprise answer is not written down.**

### 36.4 Nine-stage developer journey

| Stage | Developer does | What exists today | Friction | Status |
|---|---|---|---|---|
| **Discover** | Finds the repo, asks "does this do SSO/SCIM?" | Strong README; `docs/README.md`; this plan | Dead enterprise links; no capability matrix | Works with friction |
| **Evaluate** | Reads OpenAPI, API reference, security docs; compares to Okta/Azure requirements | 296-path spec; API reference; error-contract doc | Four conflicting spec counts; billing looks GA but is gated; enterprise docs absent | Blocked |
| **Install** | Installs pnpm/uv, sets env, starts API/web, installs Chromium | README quickstart; `.env.example`; `pnpm dev:web` / `dev:be` | `.env` contradiction; Docker/Postgres vs SQLite; no enterprise flag; Chromium missing | Works with friction |
| **Hello World** | Signs up, gets token, calls `/auth/me`, creates a workspace | Signup and `/auth/me` work | First write 403s on CSRF; SDK writes also 403 | Read works; **write blocked** |
| **Integrate** | Installs SDK, configures SSO/SCIM, maps groups/roles | TS SDK (memory/agents/health); Python SDK (same); SCIM Users only | SDK private and contract-broken; no Groups; SAML not wired; no setup guides | Blocked |
| **Debug** | Reads error body, finds request id, checks docs | RFC 7807 superset; correlation headers | `error.code` is an integer; body omits request id; no docs link; SCIM `detail` | Works with friction |
| **Upgrade** | Reads changelog, versioning policy, migration guide | `CHANGELOG.md`; `API-Versioning.md` | Versioning is "Spec Only"; changelog stale; plan changes contracts with no guide | Absent |
| **Scale** | Adds tenants, paginates, retries writes, watches limits | Per-user/IP limiter; idempotency on 3 prefixes; dual pagination | Three pagination envelopes; no tenant limit headers | Works with friction |
| **Migrate** | Backfills tenants, applies 0071–0080, moves invitations | Staged migrations; `pnpm verify:pg`; invitation table | No consumer guide, backfill runbook or rollback doc | Plan-only |

### 36.5 TTHW assessment

Named hello world: **sign up → bearer token → `GET /api/v1/auth/me`**, then the
first useful write. These are step-count estimates, not stopwatch runs.

| Path | Warm | Cold | Why |
|---|---:|---:|---|
| First authenticated **read** | 4–6 min | 20–35 min | Five env vars, API boot, signup, GET. The README is accurate. |
| First authenticated **write** | 15–30 min | 35–50 min | CSRF token + cookie dance; not documented. |
| First write **through an SDK** | Never | Never | Both SDKs omit CSRF; server returns 403. |
| First **SCIM sync** | N/A | N/A | Enterprise routes off; Users only, no Groups. |
| First **SSO login** | N/A | N/A | SAML is not wired; OIDC is Google/Microsoft-specific. Train C is the first real path. |

**Current headline: a five-minute "hello, read" and a thirty-minute "hello,
write."** For an enterprise auth product, the write path is the product.
Target after A0: **first authenticated write at or under 5 minutes warm**, and
first SAML login at or under 30 minutes after IdP metadata is in hand.

### 36.6 The eight passes

#### Pass 1 — Getting Started — 4/10

| Sev | Finding | Evidence | Fix |
|---|---|---|---|
| **Critical** | Bearer/API-key writes require CSRF, so every non-browser client is blocked on its first write. The middleware comment claims bearer APIs are CSRF-immune; the code does not implement it. | `csrf.py:139-156`; `test_csrf.py:71`; `client.ts:56-60`; `client.py:37-40` | Skip CSRF when an explicit `Authorization` or `X-API-Key` credential is present; keep double-submit for cookie auth; add an SDK write test. |
| **High** | Two incompatible env stories: `cp .env.example .env` vs "export variables". | `Setup.md:19`; `config.py:276`; `README.md:82-83`; `.env.example:58` | Pick one; either read `.env` or delete the copy instruction everywhere. |
| **High** | Setup verifies `/v1/health`, which does not exist. | `Setup.md:27,165,206,381`; `main.py:510` | Replace with `/health` and add a smoke script. |
| **Medium** | Two onboarding paths with no canonical label. | `Setup.md:15-30`; `README.md:86-93` | Label "fast path" (SQLite) vs "full stack" (Docker/Postgres/Redis). |
| **Medium** | Playwright Chromium is required for resume PDFs but absent from quickstart; failure is a 503. | `AGENTS.md` "Five things that WILL break" #5 | Add the install to quickstart or degrade clearly. |

#### Pass 2 — API / CLI / SDK Design — 3/10

| Sev | Finding | Evidence | Fix |
|---|---|---|---|
| **Critical** | The TS SDK is private, and its camelCase types do not match the snake_case wire; nothing transforms keys. | `package.json:4`; `types.ts:20-32`; `client.ts:58`; `schemas/memory.py:128-155` | Generate types from OpenAPI; transform or use snake_case; publish under a real name. |
| **Critical** | `searchMemories` sends a body the server ignores in part; filters and limits are silently dropped. | `client.ts:66-69`; `schemas/memory.py:169-184` | Align to `MemorySearch`; add a request-body contract test. |
| **High** | The Python SDK's pagination model fails validation against the memory list response. | `models.py:60-70`; `memory.py:135-140` | Use the actual envelope or fix the server. |
| **High** | Documented CLI does not exist. | `CLI.md:23-31,70-80` | Build a minimal CLI or delete the page. |
| **High** | Four public nouns: tenant, workspace, organization, org. D-032 hides only the UI label. | `plan:1892`; `main.py:549`; `plan:356`; `client.ts:10`; `API_REFERENCE.md:91` | One public vocabulary; alias or retire `/organizations`. |
| **High** | The plan has no SDK or OpenAPI workstream. New endpoints will not reach the spec or any client. | repo grep of the plan | Add regeneration to every train's definition of done. |
| **Medium** | Three pagination shapes. | `pagination-standard.md:3-9,20-22`; `REST-Standards.md:23`; `memory.py:135-140`; `models.py:60-70` | One envelope for new endpoints; Sunset old params. |

#### Pass 3 — Error Messages & Debugging — 3/10

| Sev | Finding | Evidence | Fix |
|---|---|---|---|
| **Critical** | Runtime `error.code` is an integer status, so `if (err.code === "tenant_suspended")` cannot be written. | `exception_handler.py:52-56`; `plan:394,471,523,581,632` | Make `error.code` a stable string; keep HTTP status in `status`. |
| **Critical** | The plan proposes seven error shapes: JSON `{code}`, bare `409 …`, bare `423`, `{code,feature}`, `{status,delivery}`. None has `message`, `details`, `request_id` or `docs_url`. | `plan:360,394,471,483,491,523,581,632` | One envelope and one code registry, including 202 bodies. |
| **High** | SCIM errors are FastAPI `{"detail":...}`, not RFC 7644. Okta/Azure SCIM clients expect the RFC shape. | `services/scim.py:64,86,144,205` | Add a SCIM exception handler with RFC 7644 bodies. |
| **High** | No error body carries a docs link; the target `correlationId` exists only in the design doc / debug mode. | `error-contract.md:55-72`; `exception_handler.py:171-177` | Add `request_id` and `docs_url` always. |
| **High** | Request ids are headers only; no doc tells the developer to use them. | `log.py:31-33` | Put the id in the body; document both. |
| **Medium** | `423` has no `locked_until` or `Retry-After`; the UI cannot render a countdown. | `plan:491`; design task T7 | Add both. |
| **Medium** | `402 Payment Required` is nonstandard for feature gating. | `plan:632` | Use `403` with `error.code = upgrade_required`. |
| **Medium** | `409 session_limit_reached` has no defined body; the UI needs the session chooser data. | `plan:483`; T7 | Return `{code, limit, sessions[]}` inside `details`. |

#### Pass 4 — Documentation & Learning — 2/10

| Sev | Finding | Evidence | Fix |
|---|---|---|---|
| **Critical** | The enterprise index is a catalog of phantom docs. | `docs/enterprise/README.md:29-39`; `docs/README.md:172-180` | Write them or delete the table. A 404 on the enterprise landing page is a sales blocker. |
| **Critical** | No SSO or SCIM setup guide. | `docs/backend/Authentication.md:7-122`; no plan deliverable | Add `SSO-Setup.md` and `SCIM-Setup.md` with Okta/Azure/Google walkthroughs. |
| **High** | Four OpenAPI counts: 162, 254, 279, 284; actual 296 paths / 364 operations. | `README.md:16,46,57,121`; `API_REFERENCE.md:6`; `CHANGELOG.md:13-14` | Generate counts from the spec; add a CI check. |
| **High** | API examples use `/v1/...` without `/api`, and show no CSRF step. | `API-Examples.md:17,59`; `main.py:511,519` | Regenerate examples from OpenAPI; add a CSRF section. |
| **High** | Billing endpoints are documented as GA but are enterprise-gated and off by default. | `API_REFERENCE.md:572-578`; `main.py:561-562` | Badge every gated endpoint with its flag. |
| **Medium** | SDK doc says `POST /api/v1/memory`; code uses `/api/v1/memories`. | `SDK-Documentation.md:42,168,178`; `client.ts:57` | Fix the doc; add a path-consistency test. |
| **Medium** | Versioning policy is "Spec Only" and references a missing doc. | `API-Versioning.md:8`; `docs/backend/API-Reference.md` absent | Implement it or label it aspirational at the top. |

#### Pass 5 — Upgrade & Migration — 2/10

| Sev | Finding | Evidence | Fix |
|---|---|---|---|
| **Critical** | The plan changes default tenancy, invitation semantics, error codes and RLS with no API version bump or consumer guide. | Trains A–E; `API-Versioning.md:8` | Add a migration guide with before/after requests; choose additive v1 + aliases or v2. |
| **High** | The invite response changes shape with no deprecation window. | `workspaces.py:298-304`; `plan:360` | Keep the old shape for one release or version the endpoint. |
| **High** | Tenant backfill is "dry-run + operator approval" with no script, runbook or report format. | `plan:1285-1286` | Ship `scripts/backfill_tenants.py --dry-run` with a machine-readable report and rollback section. |
| **High** | No changelog or communications plan per train; the existing changelog is stale. | `CHANGELOG.md:13-14` | Add an entry and a breaking-changes section per train. |
| **Medium** | Migrations 0071–0080 have `verify:pg` but no production rollout/rollback operator guide. | `AGENTS.md`; plan §13 | Add preflight, apply, verify, rollback, evidence. |

#### Pass 6 — Developer Environment & Tooling — 5/10

| Sev | Finding | Evidence | Fix |
|---|---|---|---|
| **Critical** | The reviewed features return 404 locally because enterprise routes default off. | `config.py:206`; `main.py:558-571` | Add `ENTERPRISE_ROUTES_ENABLED=1` to `.env.example` and a `dev-enterprise` target. |
| **High** | No local IdP or SCIM harness; testing SSO requires a real Okta/Azure tenant. | Plan C1/C3; no fixture | Add a Compose Keycloak profile and `scripts/seed_enterprise.py`. |
| **High** | `APP_BASE_URL` is introduced by the plan but absent from `.env.example` and docs. | `plan:466`; `.env.example` | Add it with a local default. |
| **High** | Env syntax is PowerShell-only; port collisions and Chromium are documented only in `AGENTS.md`. | `README.md:82-93`; `AGENTS.md` | Add `make doctor` for env, ports, Chromium and DB. |
| **Good** | Generator `--check`s, `verify:pg`, the CI watchdog and seeded test accounts are genuinely strong. | `AGENTS.md`; `ci-backend.yml:50` | Extend the same discipline to docs and SDK generation. |

#### Pass 7 — Community & Ecosystem — 2/10

| Sev | Finding | Evidence | Fix |
|---|---|---|---|
| **High** | No published SDK: TS is private; Python has no `pyproject.toml`. | `package.json:4`; `README.md` structure table; `sdk/python/setup.py` | Publish one SDK well, or remove both and document raw HTTP. |
| **High** | No API changelog, status page or deprecation channel. | `CHANGELOG.md` is product-level and stale | Add `docs/api/changelog.md` and a status link. |
| **Medium** | No auth-event webhooks for SIEM/ITSM. | `plan:500-513`; no webhook router for auth events | Add signed webhooks for `sso_login`, `scim_sync_failed`, `invitation_accepted`. |
| **Good** | `docs/SUPPORT.md` exists; the plugin SDK is an ecosystem seam. | `docs/SUPPORT.md`; `packages/plugin-sdk` | Surface support in the README. |

#### Pass 8 — DX Measurement & Feedback — 1/10

| Sev | Finding | Evidence | Fix |
|---|---|---|---|
| **High** | No TTHW metric or onboarding funnel. | No analytics in README/docs | Instrument signup → first token → first write → first invite. |
| **High** | No docs link checker; twelve dead links survived. | `docs/README.md:100,172-180`; `docs/enterprise/README.md:29-39` | Add `lychee` or a repo link check to CI. |
| **Medium** | No error-code telemetry. | `exception_handler.py` has no code counter | Count errors by code, endpoint and tenant; alert on 5xx/403 spikes. |
| **Medium** | No SSO/SCIM success metrics. | No DX metric in the plan | Track time to first SAML login, SCIM sync success, invitation acceptance. |
| **Good** | `auth_events` is the right raw material. | `plan:500-513` | Build the DX dashboard on it. |

### 36.7 DX scorecard

| Dimension | Score | Evidence | What would make it an 8 |
|---|---:|---|---|
| Getting Started | 4/10 | Honest README; CSRF blocks writes; env contradiction; wrong health path | One quickstart, CSRF fix, `make doctor` |
| API/CLI/SDK Design | 3/10 | Private TS SDK, broken search contract, no CLI, four nouns | Generated SDK, one noun model, one pagination |
| Errors & Debugging | 3/10 | Integer code; seven plan shapes; SCIM `detail` | One envelope + registry + request id + docs link |
| Documentation & Learning | 2/10 | 12 dead links; four spec counts; no SSO/SCIM guide | Link check, generated counts, four enterprise docs |
| Upgrade & Migration | 2/10 | Versioning spec-only; no migration guide; stale changelog | Version policy + guide + changelog |
| Developer Environment | 5/10 | Strong tooling; enterprise routes off; no mock IdP | Enterprise profile + seed + doctor |
| Community & Ecosystem | 2/10 | No published SDK; no API changelog/status | Publish SDK + changelog + IdP examples |
| DX Measurement | 1/10 | No TTHW, docs analytics or error telemetry | Instrument the funnel; link check; error metrics |
| **Overall (unweighted)** | **2.8/10** | | **Target after A0: 8/10** |

### 36.8 Binding error contract

All error shorthands elsewhere in this plan (`403 {"code":"..."}`,
`409 session_limit_reached`, `423`, `403 upgrade_required`) are documentation shorthand. The wire
body is the A0.2 envelope, always:

```json
{
  "success": false,
  "error": {
    "code": "tenant_suspended",
    "message": "This tenant is suspended. Contact your administrator.",
    "details": { "tenant_id": "..." },
    "request_id": "01J...",
    "docs_url": "https://docs.vaeloom.dev/errors/tenant_suspended"
  },
  "type": "https://api.vaeloom.app/errors/tenant-suspended",
  "title": "Tenant suspended",
  "status": 403,
  "instance": "/api/v1/workspaces",
  "detail": "This tenant is suspended. Contact your administrator."
}
```

Contract rules:

1. `error.code` is a **stable snake_case string**. HTTP status stays in
   `status`. `detail` is retained for backward compatibility for one release.
2. `error.request_id` is always present and equals the `X-Request-ID` header.
   `error.docs_url` is always present.
3. `error.message` is human-readable and safe to display. `error.details` is
   typed per code and never contains secrets.
4. Codes are registered in `docs/backend/Error-Codes.md`; an endpoint may not
   invent a code ad hoc.
5. `423` additionally sets `Retry-After` and
   `error.details.locked_until`.
6. `409 session_limit_reached` carries
   `error.details = {limit, sessions:[{id, ip, user_agent, last_activity}]}`.
7. Feature gating uses `403 upgrade_required`, not `402`.
8. SCIM uses RFC 7644, not the product envelope:

```json
{
  "schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"],
  "detail": "User already exists",
  "status": "409"
}
```

9. Validation errors keep `422` and put field errors in
   `error.details.fields`.
10. A success body is unchanged; only errors use the envelope.

### 36.9 API and SDK consistency findings

| Dimension | Current state | Plan before DX | Verdict / fix |
|---|---|---|---|
| **Nouns** | Tenant (JWT claim), workspace (path), organization (`/api/v1/organizations`), org (UI) | D-032 hides "organization" in the UI only | **Fail.** Tenant = billing/security boundary; Workspace = collaboration boundary; Organization internal only. Alias or retire the route. |
| **Casing** | Wire is snake_case; web client camelCases responses; requests stay snake_case; TS SDK types are camelCase | Unspecified | **Fail.** Generate SDK types from OpenAPI; document the transform boundary. |
| **Auth headers** | `Authorization: Bearer`, `X-API-Key`, `X-Tenant-Id`; CSRF on every mutating request | New endpoints unspecified | **Fail.** Exempt explicit credentials from CSRF; document the three auth modes. |
| **Idempotency** | Only consent/GDPR/approvals; SDKs never send the header | No extension | **Partial.** Honor `Idempotency-Key` on all consequential writes. |
| **Pagination** | Three shapes | New list endpoints unspecified | **Fail.** One envelope for new endpoints; Sunset old params. |
| **Error shape** | Integer `error.code`; RFC 7807 superset | Seven shapes | **Fail.** One envelope + registry. |
| **Versioning** | "Spec Only" | No bump | **Fail.** Additive v1 + aliases, or v2 for the noun/error cutover. |
| **SDK coverage** | Memory/agents/health only; TS private | No SDK work | **Fail.** At minimum auth, workspaces, invitations, SSO config, SCIM. |

### 36.10 Developer-contract prerequisite (A0)

A0 is scheduled in §4 and is binding. Its mapping to DX findings:

| A0 task | Closes | Verification |
|---|---|---|
| A0.1 CSRF explicit-credential exemption | The first-write 403; all SDK writes | Bearer `POST /api/v1/memories` → 201; cookie write without token → 403; forged Bearer + valid cookie → 401 (no fallback) |
| A0.2 Error envelope + registry | Integer codes, seven shapes, missing request id/docs link, SCIM errors | Schema test: every 4xx/5xx has string code, request id, docs link; SCIM matches RFC 7644 |
| A0.3 OpenAPI + SDK truth | Private/broken SDKs; missing spec surface | `pnpm gen:openapi`; generated TS types; contract tests for `createMemory`, `searchMemories`, pagination |
| A0.4 Local enterprise profile + docs truth | 404 enterprise routes; nine phantom docs; dead links; wrong setup | `ENTERPRISE_ROUTES_ENABLED=1` smoke; seeded SCIM token; link check green |

**A0 ships with Train A. Gate A includes it.** No Train C work starts before
Gate A is green.

### 36.11 Documentation deliverables by train

| Train | Documents | Verification |
|---|---|---|
| A (with A0) | Fixed quickstart, `Tenancy-Model.md`, `Error-Codes.md`, CSRF how-to, regenerated examples | Link check; every example executed |
| B | Session policy, MFA lifecycle, auth-events schema and export | Doc examples match tests |
| C | `SSO-Setup.md` (Okta/Azure/Google), `SCIM-Setup.md` (token, Groups, mapping), Keycloak local profile | Walkthrough against the local IdP |
| D | Billing/entitlements, `402`→`403` migration note, invoice layout after D-015 | OpenAPI badges; migration guide |
| E | Capability matrix, reference refresh, changelog/versioning policy | Generated counts; no dead links |

### 36.12 DX implementation checklist

- [ ] **1. Fix CSRF for explicit credentials.** Files: `csrf.py`,
  `test_csrf.py`, `test_session_cookies.py`. Verify: bearer `POST /memories` 201;
  cookie POST without token 403; forged Bearer + cookie 401.
- [ ] **2. Define the error envelope and registry.** Files:
  `exception_handler.py`, `error-contract.md`, `docs/backend/Error-Codes.md`.
  Verify: schema test over every 4xx/5xx.
- [ ] **3. Add `request_id` to every error body.** Files:
  `exception_handler.py`, `infrastructure/logging.py`. Verify: header equals body id.
- [ ] **4. Generate OpenAPI for enterprise routes.** Files:
  `scripts/gen_openapi.py`, `main.py`, `ci-backend.yml`. Verify: new routes in the
  spec.
- [ ] **5. Make the SDKs truthful.** Files: `sdk/typescript/src/client.ts`,
  `types.ts`, `sdk/python/src/vaeloom/client.py`, `models.py`. Verify: live
  contract tests.
- [ ] **6. Publish or delete the SDKs.** Files: `sdk/typescript/package.json`,
  `sdk/python/setup.py`. Verify: `npm pack` / `pip install .` and an external
  sample.
- [ ] **7. Write the enterprise docs.** Files: `docs/enterprise/README.md`, new
  `SSO-Setup.md`, `SCIM-Setup.md`, `Tenancy-Model.md`. Verify: link check and a
  local-IdP walkthrough.
- [ ] **8. Fix dead links and stale counts.** Files: `docs/README.md`,
  `README.md`, `API_REFERENCE.md`, `enterprise/README.md`. Verify: link checker;
  counts generated from the spec.
- [ ] **9. Add a local enterprise profile.** Files: `.env.example`,
  `docker-compose.yml`, `scripts/seed_enterprise.py`. Verify: billing and SCIM
  return 200 with the flag on.
- [ ] **10. Add `APP_BASE_URL` and enterprise vars to `.env.example`.**
  Verify: fresh clone boots with documented vars only.
- [ ] **11. Extend idempotency to consequential auth writes.** Files:
  `idempotency.py`. Verify: duplicate invitation replays; different payload 422.
- [ ] **12. Standardize pagination for new endpoints.** Files:
  `utils/pagination.py`, `pagination-standard.md`. Verify: one parameter set and
  one envelope in the spec.
- [ ] **13. Add RFC 7644 SCIM errors and Groups.** Files: `services/scim.py`,
  tests. Verify: Okta/Azure error parsing; `/v2/Groups` CRUD.
- [ ] **14. Instrument DX metrics.** Files: `auth_events`, dashboard config.
  Verify: time to first SAML login, SCIM success rate, invitation acceptance,
  error rate by code.
- [ ] **15. Add changelog and versioning entries per train.** Files:
  `CHANGELOG.md`, `API-Versioning.md`. Verify: every train has an entry and a
  compatibility note.

### 36.13 Decisions D-046 – D-060

| ID | Phase | Decision | Type | Principle | Alternative rejected |
|---|---|---|---|---|---|
| D-046 | DX | Exempt explicit `Authorization`/`X-API-Key` from CSRF; keep double-submit for cookie auth | Mechanical | P1 completeness | Exempt all non-browser requests (cannot be detected safely) |
| D-047 | DX | One error envelope with string `code`, `request_id`, `docs_url`; retain `detail` | Mechanical | P5 explicit | Per-endpoint shapes |
| D-048 | DX | SCIM errors use RFC 7644 | Mechanical | P1 completeness | Product envelope for SCIM |
| D-049 | DX | Public nouns are tenant and workspace; `/organizations` becomes an alias and is deprecated | Challenge | P6 honesty | Keep four nouns |
| D-050 | DX | Generate and publish the TypeScript SDK from OpenAPI; mark Python experimental until generated | **GATE** | P1 completeness | Keep a private, broken SDK; ship a third half-SDK |
| D-051 | DX | Local enterprise profile: Keycloak Compose + seeded SCIM token + `dev-enterprise` | Mechanical | P2 speed | Require a real IdP to test |
| D-052 | DX | Additive v1 with aliases; v2 only for the breaking noun/error cutover | **GATE** | P5 explicit | Silent breaking change |
| D-053 | DX | `Idempotency-Key` honored on all consequential auth writes | Mechanical | P1 completeness | Consent/GDPR/approvals only |
| D-054 | DX | Canonical new-endpoint pagination: `limit/offset` + `{items,total,limit,offset}` | Mechanical | P5 explicit | A fourth shape |
| D-055 | DX | TTHW target: first authenticated write ≤5 min warm; first SAML login ≤30 min after metadata | Mechanical | P1 completeness | No measured target |
| D-056 | DX | OpenAPI + SDK regeneration is in every train's definition of done | Mechanical | P5 explicit | Spec drift |
| D-057 | DX | Error codes are a registry; no ad-hoc strings | Mechanical | P5 explicit | Code sprawl |
| D-058 | DX | CI link check + spec-count generation | Mechanical | P6 honesty | Manual docs hygiene |
| D-059 | DX | Replace `402` with `403 upgrade_required` | Mechanical | P1 completeness | Nonstandard status |
| D-060 | DX | `request_id` always in the error body; headers retained | Mechanical | P1 completeness | Debug-only id |

### 36.14 TODOS.md updates (DX)

| ID | Todo | Priority | Source |
|---|---|---|---|
| T-DX1 | Bearer-write end-to-end test through CSRF and auth | P0 | Pass 1 |
| T-DX2 | Error-envelope schema test over all handlers | P0 | Pass 3 |
| T-DX3 | OpenAPI diff check in CI | P0 | Pass 2 |
| T-DX4 | SDK contract tests against a live app | P0 | Pass 2 |
| T-DX5 | Link checker and generated spec counts | P1 | Pass 4 |
| T-DX6 | Keycloak Compose profile + SCIM seed | P1 | Pass 6 |
| T-DX7 | TTHW instrumentation on signup → first write | P2 | Pass 8 |
| T-DX8 | Changelog + versioning entry per train | P1 | Pass 5 |

### 36.15 Binding train amendments

- **A/A0:** A0 is part of Gate A. All new errors in A1–A5 use the §36.8
  envelope. The invitation `202` body carries `invitation_id`, `status`,
  `delivery`; errors follow the envelope.
- **B:** `423` carries `locked_until` + `Retry-After`; `409
  session_limit_reached` carries the session list in `details`.
- **C:** SSO and SCIM ship with spec entries, SDK coverage, setup guides and RFC
  7644 errors. SAML/OIDC errors use the product envelope; SCIM uses RFC 7644.
- **D:** Feature gating uses `403 upgrade_required`. Entitlements and plans
  appear in OpenAPI. The invoice layout is documented only after D-015 is
  answered.
- **E:** Documentation polish and capability matrix only; no new contract
  surface. Any E task that would add an endpoint moves to the next train.

### 36.16 Phase completion summary

**Phase 2.5 complete.** DX overall: **2.8/10 → 8/10 target**. TTHW: first write
**15–30 min → ≤5 min**; first SAML login **N/A → ≤30 min** after IdP metadata.
Codex: **0 concerns** (`[codex-unavailable]`, not "no findings"). Claude
subagent: **43 issues (9 critical, 22 high, 12 medium)**. Consensus: **8/8 N/A**
— single voice, no fabricated agreement.

The review's final call is adopted: **do not start Train C until Gate A,
including A0.1–A0.4, is green.** SSO and SCIM are integration products; shipping
them without a CSRF fix, an error contract, an OpenAPI surface and a local test
harness produces a demo that cannot be piloted.

### 36.17 Claims ledger extension (L-42 – L-50)

| # | Claim | Mark | Evidence |
|---|---|---|---|
| L-42 | CSRF challenges every mutating request; the only skip prefix is `/scim`; a test pins that API-key writes still need CSRF | V | `csrf.py:66,139-156`; `test_csrf.py:71` |
| L-43 | Auth does not fall back to the session cookie when a Bearer header is present | V | `auth.py:154-161`; middleware order `main.py:396-398` |
| L-44 | `error.code` is the integer HTTP status; request id is header-only outside debug | V | `exception_handler.py:53,171-177`; `log.py:31-33` |
| L-45 | The spec is 296 paths / 364 operations; docs quote 162, 254, 279 and 284 | V | `specs/api/openapi.yaml`; `README.md:16,46,57,121`; `API_REFERENCE.md:6`; `CHANGELOG.md:13-14` |
| L-46 | Enterprise routes are off by default and all nine enterprise docs are absent | V | `config.py:206`; `main.py:558-571`; `docs/enterprise/README.md:29-39` |
| L-47 | The TS SDK is private, camelCase, untransformed, and its search body does not match the server model | V | `package.json:4`; `types.ts:20-32`; `client.ts:66-69`; `schemas/memory.py:169-184` |
| L-48 | The Python SDK pagination model does not match the memory list envelope | V | `models.py:60-70`; `memory.py:135-140` |
| L-49 | Idempotency covers only consent, GDPR delete and approvals | V | `idempotency.py:48-59` |
| L-50 | `/api/v1/organizations` is still mounted; Setup docs say `cp .env` and `/v1/health` | V | `main.py:549`; `Setup.md:18,27,111` |

### 36.18 Items surfaced at the Final Gate

| Item | Default if not overridden | Why the human may want to decide |
|---|---|---|
| D-050 SDK strategy | Generate + publish TS; Python experimental | Publishing obligations and support load; ties to D-016 |
| D-052 Versioning cutover | Additive v1 + aliases; v2 only for noun/error break | Consumer impact and deprecation window |
| D-049 Organization noun | Alias `/organizations` and deprecate | Public API compatibility; extends D-032 |
| D-016 Build vs buy | Frames A0.3–A0.4 and all of Train C | A buy decision shrinks the SDK/docs surface |

---

## 37. Phase 3 — Engineering review (autoplan)

> **Voice:** `[subagent-only]`. Codex CLI is not installed (`[codex-unavailable]`).
> The Claude engineering subagent ran independently with no prior-phase context.
> Every load-bearing finding below was re-verified against `master @ 3f393d6e`
> before it was written here. No test suite was executed in this phase; no pass
> count or coverage figure is claimed.

### 37.1 Verdict

**NOT READY — conditional go after five amendments.**

The plan's evidence discipline holds: eleven of the twelve checked claims match
code, and the one exception is a design trap rather than a false claim. But the
review found three defects the plan did not name, all inside Gate A's blast
radius:

1. `POST /scim/tokens` is unauthenticated and `/scim` is a public prefix. The
   A0.4 recipe would make anonymous token minting reachable.
2. `require_role("admin")` can never pass for a Vaeloom-issued JWT. The admin
   console and IAM surface are unreachable, not merely gated.
3. The rate limiter keys on an unverified `Authorization: Bearer` value, so a
   caller can rotate a random header to get a fresh login bucket per attempt.

The migration chain and train structure are sound. No architectural rework is
needed. The five amendments in §37.11 close the gate conditions.

### 37.2 Claim verification (C1–C12)

Legend: **V** = verified in code; **V+** = verified but understated; **V?** =
verified with a design trap; **P** = partly right, wrong mechanism.

| # | Plan claim | Verdict | Evidence | What it actually means |
|---|---|---|---|---|
| C1 | Signup uses one shared `default` tenant | **V** | `services/auth_service.py:147-159`; workspace per user `:218-223` | Every signup finds or creates `Tenant(slug="default")`. The per-user workspace does not compensate: tenant-scoped reads still span all users. |
| C2 | Workspace invites are tenant-blind and send no email | **V+** | `routers/workspaces.py:232-304` | The target is resolved by global email (`:275`), inserted into the caller's workspace with no tenant check (`:286-294`), every exception is swallowed (`:295-296`), and the route always returns 201 `"invited"` (`:298-304`). `OrganizationInvitation` already exists (`schema.py:1771-1795`) and is unused here. |
| C3 | SAML JIT creates users without tenant/workspace; no `InResponseTo`/`RelayState` replay check | **P** | `routers/auth.py:673,691-692,700-764`; `services/saml.py:164-219`; `schema.py:40`; `auth_service.py:1244-1245` | The conclusion is right, the mechanism label is not. `InResponseTo` is the replay control; `RelayState` is a return-URL carrier that needs same-origin validation. `req_id` is generated (`:673`) and never persisted; the callback reads neither field; JIT creates `User(...)` with no tenant (`:753`), and the JWT omits the tenant claim. Signature verification is real and fail-closed (`saml.py:198-219`), but there is no `Destination` check and no one-time assertion cache. |
| C4 | Password reset already revokes sessions and sets a cutoff | **V** | `auth_service.py:1224-1231`; watermark `:897-913` | Correct. Train B needs a regression test and a negative control (another user's sessions survive), not a rebuild. |
| C5 | Rate limiter runs outside Auth/Tenant | **V+** | `main.py:390-416`; `rate_limit.py:257-318` | Ordering is correct. The consequence is worse than stated: `request.state.user_id` is unset, the API-key limiter at `:264-265` is dead, and the fallback hashes any Bearer string at `:281-292`. |
| C6 | One shared `ENCRYPTION_KEY` derives a single Fernet key | **V** | `services/encryption.py:19-31,51-80` | Key is SHA-256 → urlsafe-base64 → Fernet; no key id, rotation, or KMS seam. `EncryptedString` passes non-Fernet values through (`:51-60`), so plaintext rows remain readable. |
| C7 | `vaeloom_app USING (true)` remains on scopeless tables; `p_tenants_select` is scoped at head | **V** | `0052:206-214` vs `:284-286`; `0053:192-208`; `0054:50-58`; `0055:49-58`; `0056:175-194`; `0068:175-177`; `0047:130-143` | Correct, including the B2 self-correction. The open `p_tenants_select` exists only in `0052`'s downgrade. `vaeloom_app USING (true)` survives on the 7 scopeless tables from `0053`, 2 from `0054`, `outbox_events` from `0055`, 5 registries from `0056`, `memory_records` from `0068`, and the marketplace pair. The exact count must be generated from the chain, not typed. |
| C8 | `PasswordPolicy` / session settings are never enforced | **V** | `tenant_settings.py:15-30`; `auth_service.py:558-599`; signup `:121-123` | `issue_token` creates unlimited sessions with no idle timeout, no `max_concurrent_sessions`, no `mfa_required` check. Signup hardcodes `len(password) >= 8`; uppercase/number defaults are unenforced. |
| C9 | No HIBP/passkeys/Bloom/risk/step-up/HSM; JWT is HS256 | **V** | `config.py:55`; repo-wide grep | Correct. Only catalog descriptions and test payloads mention `passkey`/`pwned`. |
| C10 | `0066` asserts schema-wide RLS coverage | **V** | `0066_force_schema_wide_rls.py:44-118` | Correct, but it is a **presence** assertion. A `USING (true)` policy satisfies RLS, FORCE, and "at least one policy". `0074` must inspect `pg_policies.qual` text, not policy counts. |
| C11 | A0.1 explicit-credential CSRF exemption is safe | **V?** | `csrf.py:132-173`; `session_cookies.py:159-193`; `auth.py:154-161`; `test_csrf.py:71-81` | Sound only if the predicate is `Bearer ` or `X-API-Key`. The existing helper returns True for **any** `Authorization` header (`session_cookies.py:168-169`). `Basic …` + session cookie would skip CSRF and authenticate via the cookie. Do not reuse the helper unchanged. |
| C12 | Frontend lacks passkeys, step-up, trust badges, tenant chip, transfer confirmation | **V** | `apps/web/src` grep; `settings/security/page.tsx:7,32-69`; `admin/page.tsx:95,163-165` | Correct. Security settings contain MFA and active sessions only; the admin page is a read-only user table. The design work is greenfield. |

### 37.3 New findings N1–N4, re-verified in this session

| # | Finding | Direct evidence | Why it matters |
|---|---|---|---|
| N1 | `POST /scim/tokens` is unauthenticated | `services/scim.py:105-129` declares `tenant_id: Query(...)` with only `Depends(get_db)`; `middleware/auth.py:43-46` lists `/scim` in `PUBLIC_PREFIXES`; `main.py:561-570` mounts it when enterprise routes are enabled; `verify_scim_token` falls back to a global token with `tenant_id=None` (`scim.py:83-86`) | Anyone can mint a bearer for any tenant, then create users in it. A0.4's "seeded SCIM token" recipe makes this reachable. |
| N2 | `require_role("admin")` can never pass | `dependencies.py:19-23` returns `request.state.user`; `middleware/auth.py:333` stores the raw JWT payload; `auth_service.py:1234-1246` emits only `jti/sub/email/iat/exp/tenant_id`; `require_role` reads `roles` or `realm_access.roles` (`dependencies.py:56-64`); `iam.py` and `admin_console.py` use it on every route | Every admin/IAM/tenant-provisioning endpoint returns 403 for a normal Vaeloom user. A8 must define the role source, not just the enum. |
| N3 | Rate-limit identity is caller-controlled | `rate_limit.py:281-292` hashes any `Bearer ` value when `user_id` is unset; `:264-265` requires `request.state.user_id`, which is unset before Auth (`main.py:396-416`) | Rotating a random Bearer header yields a fresh bucket per login attempt. API-key clients are throttled on the IP default instead of their own bucket. |
| N4 | RLS documentation contradicts itself | `docs/security/RLS-SERVICE-POLICY-EXPOSURE.md:3-7` says remediated; `:25-46` still lists 26 grants; `:53-60` says the fix was not applied; `AGENTS.md` repeats "~25 tables" | A0.4 claims "docs truth"; this is the largest false statement in the docs set and must be fixed there, not deferred. |

Two more defects are confirmed but belong to the trains that own them:

- **SAML JIT is tenantless.** `routers/auth.py:753` creates
  `User(email=..., auth_provider='saml')` with no `tenant_id`; `User.tenant_id`
  is nullable (`schema.py:40`), and `issue_login_response` therefore mints a
  token with no tenant claim. This is A3.
- **Session policy is decorative.** `tenant_settings.py:15-30` defines the
  policy; `issue_token` (`auth_service.py:558-599`) never reads it. This is B2.

### 37.4 Dependency graph

```
                         ┌──────────────────────────────┐
                         │ A0  Developer contract       │
                         │ A0.1 CSRF  A0.2 errors       │
                         │ A0.3 SDK   A0.4 docs/profile │
                         └──────────────┬───────────────┘
                                        │
   ┌────────────────────────────────────▼───────────────────────────────────┐
   │ Train A — tenancy correctness (P0, blocks everything)                  │
   │ A1 signup tenant ──► A2 invitations ──► A3 SAML binding + replay cache │
   │ A4 tenant status ──► A5 staged RLS ──► A6 rate limit ──► A7 allowlists │
   │ A8 role model (D-061)                                                   │
   │ Migrations: 0071 classify → 0072 dual-write → 0073 enforce → 0074 assert│
   └────────────────────────────────────┬───────────────────────────────────┘
                                        │ Gate A (final + red runs)
                                        ▼
   ┌───────────────────────────────────────────────────────────────────────┐
   │ Train B — auth correctness (P0/P1)                                    │
   │ B1 login identity-first · B2 lockout · B3 MFA lifecycle · B4 reset    │
   │ B5 sessions · B6 verification email · B7 enumeration · B8 audit       │
   └────────────────────────────────────┬──────────────────────────────────┘
                                        │ Gate B
                                        ▼
   ┌───────────────────────────────────────────────────────────────────────┐
   │ Train C — enterprise identity (P1)                                    │
   │ C1 SSO configs · C2 SAML hardening · C3 SCIM Groups · C4 passkeys     │
   │ C5 step-up · C6 risk · C7 asymmetric signing · 0078 scim_groups       │
   └────────────────────────────────────┬──────────────────────────────────┘
                                        │ Gate C
                                        ▼
   Train D billing (0080 ledger) ──► Gate D ──► Train E UX/scale ──► Gate E
```

**Blocking edges the plan did not draw:**

```
N1 SCIM token auth ──► A0.4 enterprise recipe ──► Gate A
N2 role claims     ──► A8 / admin console     ──► Gate A
N3 limiter spoof   ──► A6 (ordering alone is insufficient) ──► Gate A
C3 replay cache    ──► A3 (moved out of C2)   ──► Gate A
C11 predicate      ──► A0.1 (do not reuse helper) ──► Gate A
```

The plan's rule "no train starts before the previous gate is green" is correct.
The graph shows why Gate A absorbs N1–N3 instead of deferring them to B/C.

### 37.5 Code quality findings F1–F12

| # | Severity | Finding | Evidence | Fix |
|---|---|---|---|---|
| F1 | **P0 when enterprise routes are enabled** | Unauthenticated SCIM token minting | `scim.py:105-129`; `auth.py:43-46`; `main.py:570` | Require a tenant admin, derive `tenant_id` from the caller, remove or bind the global fallback. Test: anonymous 401; cross-tenant 403; minted token writes only in its tenant. |
| F2 | **P1** | Admin role gate is unpassable | `dependencies.py:49-64`; `auth_service.py:1237-1246`; `auth.py:333` | Resolve roles from membership per request (D-061) or mint a signed claim. Prove admin 200 / member 403. |
| F3 | **P1** | Rate-limit bucket is attacker-chosen | `rate_limit.py:281-292` | Do not key on unverified headers before Auth. A6's inner limiter is the fix; add the Bearer-rotation regression now. |
| F4 | **P1** | Cross-tenant workspace invites | `workspaces.py:275,286-304` | A2's invitation record + tenant check + acceptance. Negative controls: tenant-A admin inviting tenant-B user creates zero `WorkspaceUser` rows; reused/expired token 409/410; different email 403. |
| F5 | **P1** | SAML replay and tenantless JIT | `auth.py:673,700-764`; `saml.py:164-219` | Persist the request ID with a TTL, require and consume `InResponseTo`, validate `Destination`, bind tenant from the IdP config. Move the minimal cache into A3. |
| F6 | **P1** | Session policy is decorative | `tenant_settings.py:15-30`; `auth_service.py:558-599` | Enforce in `issue_token` (evict oldest) and on refresh (idle timeout). Frozen-clock tests: 6th login evicts; 481-minute session 401. |
| F7 | **P2** | CSRF helper is broader than the auth predicate | `session_cookies.py:168-170`; `auth.py:154-161` | A0.1 uses `startswith("Bearer ")` / `X-API-Key` directly. Tests: `Basic` + cookie 403; `Bearer garbage` + cookie 401 (no fallback). |
| F8 | **P2** | RLS docs are self-contradictory and stale | `RLS-SERVICE-POLICY-EXPOSURE.md:3-7,25-46,53-60`; `AGENTS.md` | Rewrite from the migration chain in A0.4; generate the table count; add a CI check that the number is derived. |
| F9 | **P2** | TS SDK `tenantId` is inert | `client.ts:42-49`; `tests/middleware/test_tenant.py:45` | D-050 decides: remove the field or make it a server-validated workspace selection. Do not leave a config that silently does nothing. |
| F10 | **P2** | Tests pin the broken behavior | `tests/middleware/test_csrf.py:71-81`; `tests/test_workspaces.py:205-216` | Flip both tests in A0.1/A2. Attach the red run on `3f393d6e`; a test that passes before and after proves nothing. |
| F11 | **P2** | Idempotency excludes the new write paths | `idempotency.py:47-59` | Add keys to invitation creation and billing writes when those paths land. |
| F12 | **P3** | `RelayState` is an open-redirect seed | `auth.py:691-692` | Validate scheme + host in the same change that starts consuming it. |

**What the plan gets right:** the claims ledger is evidence-dense and
self-correcting; the migration train is staged and reversible; `0074` as an
assertion-only migration is the right shape if it inspects predicates; A0 before
A is the correct dependency; SAML signature verification is already fail-closed;
reset already revokes sessions and should not be rebuilt.

### 37.6 Test review — diagram and plan

**Principle:** the current scoped suite can be green while every defect above is
live. Gate A is defined by **new** tests that fail on `3f393d6e`, plus negative
controls that prove the denial paths.

#### Fail-before / pass-after matrix

| # | Behavior | Fail-before (red on `3f393d6e`) | Pass-after | Negative control |
|---|---|---|---|---|
| T1 | Signup creates a distinct tenant + workspace + OWNER membership | Two signups resolve to `Tenant(slug="default")` | Two distinct tenants; slug unique; membership row exists | Duplicate slug retries once, then 409 |
| T2 | Invitations are tenant-scoped | Tenant-A admin invites tenant-B user → `WorkspaceUser` row exists | 202/201; no membership until acceptance; token hashed, expiring, single-use | Cross-tenant acceptance 403; reused token 409/410; unknown email creates no row |
| T3 | SAML replay rejected | Same assertion twice → two sessions | Second callback 401/409; request ID consumed | Wrong `InResponseTo`, wrong `Destination`, expired, unsigned → 401 |
| T4 | SAML JIT binds tenant | JIT user `tenant_id = NULL`; token has no tenant | User + workspace + membership from IdP config; token carries tenant | Unknown domain 403; email collision across tenants 409 |
| T5 | Reset revokes sessions | Already passes (regression) | Old access token 401; refresh 401; cutoff row present | Another user's sessions remain ACTIVE |
| T6 | Rate-limit identity is stable | Rotating `Authorization: Bearer <random>` on `/auth/login` yields new buckets | Same bucket regardless of header; API-key client uses 500/min bucket | No credential → IP bucket; two keys behind one IP → separate buckets |
| T7 | A0.1 CSRF exemption is narrow | Bearer POST without CSRF 403 (current defect) | Bearer POST 201; cookie POST without token 403 | `Authorization: Basic` + cookie 403; `Bearer garbage` + cookie 401 |
| T8 | Session policy enforced | 6th login creates a 6th session | Oldest revoked; idle timeout 401 after policy window | Other user unaffected; re-login after eviction works |
| T9 | RLS assertion catches `USING (true)` | `0066` passes on a planted `USING (true)` policy | `0074` raises on the planted policy; passes on scopeless tables | Real PG only (`pnpm verify:pg`); SQLite skips, so it must not be marked green there |
| T10 | SCIM token minting requires admin | Anonymous POST `/scim/tokens?tenant_id=…` 201 | 401 anonymous; 403 cross-tenant admin; 201 tenant admin | Global `SCIM_TOKEN` cannot create a tenantless user |
| T11 | Frontend truth | No passkey/step-up/tenant chip/transfer UI | E2E: passkey register/sign-in; `403 step_up_required` opens modal and retries once; tenant chip shows active tenant; transfer requires typed confirmation | Reduced-motion, keyboard-only, 200% zoom; cancel leaves no mutation |

#### Test layers

```
unit (pure policy, token, hashing)          fast, no DB
   │
   ▼
middleware contract (TestClient + mocks)    ordering, CSRF, 401/403 shapes
   │
   ▼
PG integration (`pnpm verify:pg`)           RLS predicates, migrations 0071-0074
   │
   ▼
live provider (`tests/integration/module05`) SAML/OIDC/SCIM, no mocks
```

#### Commands and caveats

- Scoped: `uv run --project apps/api python -m pytest apps/api/tests/<path> -q`
- Whole suite (serial): `uv run --project apps/api python -m pytest apps/api/tests/ -q -o addopts=""`
- PG proof: `pnpm verify:pg` (Docker required; the only place `0066`/`0074` run).
- Web: `cd apps/web && npx jest`; typecheck `npx tsc --noEmit`.
- Do not trust `-n 4` on Windows (xdist/asyncio crash documented in `AGENTS.md`); do not add `-q` to the CI core suite.

**Gate A test gate:** T1–T10 pass serially; T9 passes on real PG; T11 covers the
UI shipped in A0/A; the red-run output for T1–T3/T6/T7/T10 on `3f393d6e` is
attached. A suite that was green before the change is not evidence.

### 37.7 Performance review

| Area | Current cost | Risk | Recommendation |
|---|---|---|---|
| RLS GUCs | 3 `set_config` round trips per request (`tenant.py:70-75`) | Triples pre-handler queries; PgBouncer transaction pooling makes them per-transaction | Collapse into one `SELECT set_config(...), set_config(...), set_config(...)` in A5; measure before/after |
| Auth | JWT decode (HS256) + session lookup per request | HS256 is microseconds; DB lookup dominates | Keep; any cache staleness must be bounded by the revocation watermark |
| Rate limit | 4 Redis ops per request (`ZREMRANGEBYSCORE`, `ZCARD`, `ZADD`, `EXPIRE`) | Fail-open on outage (`:297-305`) | Pipeline is already used; fix the bucket key before scaling |
| Login | bcrypt/Argon2 | CPU-bound; lockout is the real control | N3 spoof makes brute force cheap today; fix before tuning cost |
| Migration `0072` | Backfill of new tenant/workspace columns | Long locks on large tables | Batch by PK range; `CREATE INDEX CONCURRENTLY`; nullable add is metadata-only on PG 11+ |
| `0074` assertion | `pg_policies` scan at migration time | Trivial | Inspect `qual`/`with_check`, not `count(*)` |
| SAML replay cache | One insert + unique constraint per login | Negligible; DB is auditable | Do it in A3, not C2 |
| Invite email | None today | Synchronous SMTP in-request adds seconds and a failure path | Queue it; email work must be async |
| Asymmetric signing (C7) | RS256/ES256 verify slower than HS256 | Per-request CPU at scale | Accept; cache JWKS, not tokens |

A6 and A5 should carry a micro-benchmark (p50/p95 with and without the GUC
bundle; limiter overhead per request). Do not publish numbers without measuring.

### 37.8 Failure modes registry (engineering)

| # | Trigger | Observable | Blast radius | Containment | Test |
|---|---|---|---|---|---|
| 1 | Enterprise routes enabled with current SCIM router | Anonymous 201 from `/scim/tokens`; user created in another tenant | Full tenant takeover | Fix F1 before A0.4; keep routes off in shared envs | T10 |
| 2 | Tenant-A admin invites tenant-B email | Membership row without acceptance | Cross-tenant access | A2 invitation record + tenant check | T2 |
| 3 | SAML assertion replayed | Two sessions from one assertion | Account takeover until expiry | InResponseTo cache + one-time consume | T3 |
| 4 | SAML JIT user with `tenant_id=NULL` | Token has no tenant claim; scoped reads return zero rows | Lockout or unscoped fallback | A3 binding; reject unknown domain | T4 |
| 5 | A0.1 implemented with `has_explicit_credential` | `Basic` + cookie skips CSRF | CSRF bypass for cookie sessions | Predicate must be `Bearer ` / `X-API-Key` | T7 |
| 6 | Rate-limit store outage | Requests fail open; warning + metric | Flood reaches auth/DB | Accepted trade-off; alert on `rate_limit_degraded` | Ops drill |
| 7 | RLS GUC set after session block | Query returns zero rows, no error | Silent invisibility | Session-first reads; detect via query-level tests | T9 |
| 8 | `0074` assertion fails in prod | Deploy blocked at migration | Release stall, no data loss | Assertion-only, no-op downgrade; staging first | `pnpm verify:pg` |
| 9 | Invite retry / duplicate submit | Duplicate rows or emails | Noise, possible privilege duplication | Idempotency key | T2 + retry test |
| 10 | SDK `tenantId` trusted by a caller | Header ignored; requests use token tenant | Confusing 403/404, not a breach | Remove or validate the field | SDK contract test |

### 37.9 TODOs and open decisions

**Must fix before Gate A**

1. **SCIM token auth (N1/F1).** Auth dependency, caller-derived tenant, remove or bind the global fallback, T10.
2. **Role source (N2/F2).** D-061, roles in the token or per-request membership, admin-200/member-403 proof.
3. **A0.1 predicate (F7).** `startswith("Bearer ")` / `X-API-Key`; `Basic` + cookie test.
4. **SAML replay in A3 (F5).** Move the request-ID cache out of C2; validate `Destination` and `RelayState`.
5. **Flip the pinned tests (F10).** `tests/middleware/test_csrf.py:71-81` and `tests/test_workspaces.py:205-216`; attach red-run evidence.

**Same train**

6. Rate-limit bucket key (F3): A6 reorders; add the spoof test and fix the API-key branch.
7. RLS docs and `AGENTS.md` count (F8): rewrite from the migration chain in A0.4; generate the number.
8. SDK `tenantId` (F9): decide in D-050; remove or validate.
9. Idempotency for invitations/billing (F11): add keys when the write path lands.
10. `RelayState` allowlist (F12): validate scheme + host in A3.

**Open decisions carried by the plan**

- **D-014** asymmetric signing: Gate C; not a Gate A blocker, but `kid`/JWKS design should be fixed before external IdP integration.
- **D-015** billing model: Gate D; billing code is a stub, no Gate A dependency.
- **D-016** build vs buy: F1/F2 make "build" look more expensive than the plan's estimate; revisit before Train C.
- **D-049** org noun, **D-050** SDK strategy, **D-052** versioning: docs/DX only for Gate A.
- **D-061** role claim source: **new**, decides A8 and the admin console.
- **CH-01** Bloom, **CH-02** ICP, **CH-03** compliance: not code; they must not block Gate A.

The repository has no root `TODOS.md`; these items are recorded here and in
§33 rather than creating a new root file without the owner's consent.

### 37.10 Scorecard (judgment, not measurement)

| Dimension | Current | After Gate A | Rationale |
|---|---:|---:|---|
| Tenant isolation | 2 | 6 | Shared `default` tenant, cross-tenant invites, tenantless JIT; A1–A4 address all three |
| Authentication | 4 | 6 | Reset revocation and MFA exist; lockout, verification, session policy, replay are missing |
| Authorization / roles | 2 | 5 | `require_role` is unpassable; workspace roles are ad hoc; A8 is the first real model |
| RLS depth | 4 | 7 | `0066` coverage is real; `USING (true)` on scopeless tables remains; `0074` adds predicate assertions |
| Enterprise identity | 3 | 3 | SAML partial, SCIM no Groups, OIDC/passkeys absent; Train C |
| Test evidence | 3 | 6 | Scoped suite green, but two tests pin bugs; Gate A adds red-run evidence |
| Frontend truth | 3 | 5 | MFA/sessions exist; passkeys, step-up, tenant chip, transfer absent |
| Docs truth | 3 | 7 | RLS doc contradicts itself; A0.4 is the right fix |
| Migration safety | 6 | 8 | Staged, reversible chain; assertion-only `0074` is correct |
| Developer contract | 2 | 6 | SDK cannot write; A0.1–A0.3 fix it |

**Simple mean (judgment only):** current ≈ 3.2/10; after Gate A ≈ 5.9/10.

**Plan quality:** 8/10 for evidence discipline and self-correction; 6/10 for
completeness (missed N1–N3); 7/10 for sequencing (replay deferred too far). Net:
a strong plan that needs a security addendum, not a rewrite.

### 37.11 Gate A readiness

**Verdict: NOT READY — conditional.**

Gate A as written would ship a developer contract and tenancy fixes on top of
three defects it does not name. Its acceptance ("scoped suite + new tests green")
is insufficient because the current suite is green while the defects are live.

**Conditions for GO**

1. **A0.4 includes F1.** Fix SCIM token auth or keep `ENTERPRISE_ROUTES_ENABLED`
   off in the recipe and state that the local profile is single-tenant and
   untrusted. The former is strongly preferred; a seeded token is not a
   mitigation for an unauthenticated mint endpoint.
2. **A8 includes F2.** Define the role source (D-061), add roles to the token or
   resolve them per request, and prove an admin can reach `/admin/tenants` and a
   member cannot.
3. **A0.1 includes F7.** Narrow the predicate and test `Authorization: Basic` +
   cookie. The stated safety argument is correct only for `Bearer `.
4. **A3 includes F5.** Tenant binding without `InResponseTo` consumption leaves a
   cross-tenant replay window. The cache is small and belongs with the binding.
5. **Gate A evidence includes red runs.** Attach the failing output of
   T1–T3/T6/T7/T10 on `3f393d6e`, then the passing output after. Without that,
   "new tests green" is not evidence.

**Non-blocking, in parallel:** F8 docs rewrite; F9 SDK tenant field; F11
idempotency; F12 RelayState allowlist; a `pnpm verify:pg` job that plants a
`USING (true)` policy and requires `0074` to fail.

**What flips this to GO:** a short addendum with four items (SCIM auth, role
source, CSRF predicate, replay placement) plus red-run evidence. No architectural
rework.

### 37.12 Amendments applied to this plan

| Area | Amendment |
|---|---|
| A0.1 | Predicate must be `startswith("Bearer ")` or `X-API-Key`; `has_explicit_credential` is not reusable; `Basic` + cookie test added |
| A0.4 | Recipe gated on authenticated SCIM token minting; anonymous-401 / cross-tenant-403 tests required |
| A3 | Minimal one-time SAML request cache moved from C2; `InResponseTo`, `Destination`, `RelayState` included |
| A6 | Pre-auth Bearer-hash branch fixed; Bearer-rotation and API-key bucket tests added |
| A8 | D-061 added; reachability acceptance (admin 200, member 403) added |
| C2 | Narrowed to per-tenant hardening that extends A3, not the first replay control |
| Gate A | SCIM auth, admin reachability, `Basic` + cookie denial, replay denial, and red-run evidence added |
| §2 ledger | L-51 – L-56 added |
| §34 | D-061 added to the Final Gate table |

### 37.13 Claims ledger extension (L-51 – L-56)

| # | Claim | Mark | Evidence |
|---|---|---|---|
| L-51 | `POST /scim/tokens` has no authentication dependency; `/scim` is a public prefix; the router is mounted only when enterprise routes are enabled | V | `services/scim.py:105-129`; `middleware/auth.py:43-46`; `main.py:561-570` |
| L-52 | `require_role("admin")` can never pass for a Vaeloom-issued JWT: `_create_jwt` emits no `roles`, and middleware stores the raw payload | V | `auth_service.py:1234-1246`; `middleware/auth.py:333`; `dependencies.py:19-23,56-64`; `routers/iam.py`; `routers/admin_console.py` |
| L-53 | Rate limiting hashes any unverified `Bearer` value into the bucket key; the API-key branch requires `request.state.user_id`, which is unset before Auth | V | `rate_limit.py:264-265,281-292`; order `main.py:396-416` |
| L-54 | `has_explicit_credential` returns True for any `Authorization` header, while auth only treats `Bearer ` as explicit | V | `session_cookies.py:168-170`; `middleware/auth.py:154-161` |
| L-55 | The RLS exposure doc contradicts itself and repeats a stale ~25-table count | V | `docs/security/RLS-SERVICE-POLICY-EXPOSURE.md:3-7,25-46,53-60`; `AGENTS.md` |
| L-56 | Two tests pin the broken behavior: API-key writes must 403; a workspace invite returns 201 `"invited"` with no record or membership check | V | `tests/middleware/test_csrf.py:71-81`; `tests/test_workspaces.py:205-216` |

### 37.14 NOT in scope and what already exists (Eng view)

The Eng review does not expand scope. §29 remains the "NOT in scope" list and
§30 remains the reuse list. The review adds one sequencing constraint: the
minimal SAML replay cache is no longer deferred to Train C, because Train A
creates the cross-tenant binding that a replay would exploit.

Reuse confirmed: SAML signature verification, password-reset revocation and
cutoff, MFA, `OrganizationInvitation`, the staged RLS chain, the queue worker's
tenant context, and the existing CSRF/denial envelopes.

### 37.15 Engineering completion summary

```
+====================================================================+
|            ENGINEERING REVIEW — COMPLETION SUMMARY                 |
+====================================================================+
| Verdict              | NOT READY — conditional                     |
| Claims checked       | 12 (11 verified, 1 design trap)             |
| New defects          | 3 Gate A blockers + 1 docs contradiction    |
| Code findings        | 12 (1 P0, 5 P1, 5 P2, 1 P3)                 |
| Test gaps            | 11 new tests required                       |
| Performance risks    | 9 reviewed, 2 carry a micro-benchmark        |
| Failure modes        | 10 registered, 3 Gate A blockers            |
| Decisions added      | D-061                                       |
| Ledger extension     | L-51 – L-56                                 |
| Score (judgment)     | 3.2/10 now → 5.9/10 after Gate A            |
+====================================================================+
```

---

<!-- AUTOPLAN-REVIEW-ARTIFACTS: CEO complete. Design complete. DX complete. Eng complete. Final Approval Gate approved. -->

---

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
|--------|---------|-----|------|--------|----------|
| CEO Review | `/plan-ceo-review` | Scope & strategy | 1 | issues_open (plan v3) | 27 findings — 5 critical, 12 high, 10 medium; verdict RETHINK, all re-verified and folded into the five trains |
| Codex Review | `/codex review` | Independent 2nd opinion | 0 | unavailable | `[codex-unavailable]` — Codex CLI not installed; every dual-voice phase ran `[subagent-only]`, no consensus claimed |
| Eng Review | `/plan-eng-review` | Architecture & tests (required) | 1 | conditional go | 12 code findings (1 P0, 5 P1, 5 P2, 1 P3), 11 test gaps, 3 Gate A blockers, 5 amendments accepted (D-061 added) |
| Design Review | `/plan-design-review` | UI/UX gaps | 1 | issues_open | 7 passes scored 3/10 → 9/10; 19 decisions D-027…D-045; structural findings fixed |
| DX Review | `/plan-devex-review` | Developer experience gaps | 1 | issues_open | 43 findings — 9 critical, 22 high, 12 medium; 2.8/10; A0 inserted before Train A |

**VERDICT:** CEO + DESIGN + DX + ENG reviewed. Eng review was NOT READY — conditional go after five amendments; all five are applied in §37.12 and Gate A carries the added acceptance. The plan was approved as-is at the Final Approval Gate with all nine gate defaults, and Train A (starting with A0) is authorized. Gate A remains the hard stop before Train B.

**UNRESOLVED DECISIONS:**
- CH-02 — self-serve signup tenant model: dedicated tenant per signup (recommended default) vs domain-matched join; **resolved at A1 — dedicated tenant per signup (D-064)**.
- CH-03 — invitation delivery in Train A: transactional email provider vs link-only handoff; **resolved at A2 — durable invitation record + email attempt, `delivery: "sent" | "pending"`, never a fake success**.
- D-015 — BYOK envelope KEK/DEK sequencing before per-tenant SSO secrets; resolved at Train D unless overridden.

---

## 38. Gate A evidence (A0 + Train A)

> **Scope of this section.** Gate A covers **A0** (developer contract) and
> **Train A** (tenancy correctness: A1–A8, T6). It does **not** cover Train B
> (authentication correctness: password policy, MFA, lockout, reset,
> verification, session policy, auth-event ledger, passwordless). Everything
> below was executed in this workspace; every number was measured, not
> estimated. Commands are reproducible from the repository root.

### 38.1 Gate A acceptance checklist

| # | Gate A acceptance criterion (§4) | Result | Evidence |
|---|---|---|---|
| 1 | Bearer write → 201 | **PASS** | `apps/api/tests/security/test_csrf.py` — bearer POST 201; bearer mutations reach the route (422 without a body) |
| 2 | Cookie write without CSRF token → 403 | **PASS** | same file — cookie mutation without the double-submit token → 403 |
| 3 | Every 4xx carries a string code + request id | **PASS** | `apps/api/tests/test_error_envelope.py`; `apps/api/src/api/errors.py`; `docs/backend/Error-Codes.md` |
| 4 | OpenAPI contains the new routes | **PASS** | `specs/api/openapi.yaml` — 352 paths / 439 operations; `scripts/gen-sdk-types.mjs --check` in sync |
| 5 | Local enterprise smoke passes | **PASS** | `docs/enterprise/Local-Enterprise-Profile.md` — seed, SCIM, and a live Keycloak SAML round-trip (§38.7) |
| 6 | No dead enterprise link | **PASS** | `scripts/check_doc_links.py` + `scripts/doc_link_baseline.txt`; only **new** broken links fail CI |
| 7 | SCIM token minting authenticated (anonymous 401, cross-tenant 403) | **PASS** | `apps/api/tests/security/test_stage2_zero_trust.py`; pinned-status table in `apps/api/tests/test_allowlist_agreement.py` |
| 8 | Provisioned admin reaches the admin surface; a member cannot | **PASS** | `apps/api/tests/test_admin_console.py`; roles resolved per request (D-061) |
| 9 | `Authorization: Basic` + valid cookie → 403 | **PASS** | `apps/api/tests/security/test_csrf.py` — Basic is not an explicit credential |
| 10 | A replayed SAML assertion is denied | **PASS** | Live: identical signed assertion replayed → `401 saml_replay_detected` with the full envelope (§38.7) |
| 11 | Scoped auth/tenancy suite + new Train A tests + `pnpm verify:pg` green | **PASS** | §38.5; `pnpm verify:pg` → `VERIFICATION PASSED` (9 steps) |
| 12 | Manual two-tenant canary (A cannot read B) | **PASS** | `apps/api/tests/test_organization_tenant_isolation.py`; `apps/api/tests/test_memory_endpoint_coverage.py`; `apps/api/tests/test_enterprise_memory.py` (§38.6) |
| 13 | **The app works in a browser**, not only in the suite | **PASS** | §38.12 — signup → dashboard → settings → consent → login → log out → the full A1/A2 invitation journey, with **zero 4xx/5xx** on the happy paths and **404 / 400 / 400** on the negative controls. Seven defects the suite could not see (F-A19…F-A21, F-A22…F-A25) were found by this walkthrough and are fixed |

### 38.2 A0 — developer contract

**A0.1 — explicit-credential CSRF exemption.** `apps/api/src/api/middleware/csrf.py`
and `apps/api/src/api/services/session_cookies.py`. The predicate is
`Authorization.startswith("Bearer ")` (exact prefix) or a non-empty
`X-API-Key`. `Basic` and a bare cookie are **not** explicit credentials, so a
cookie-authenticated write still needs the double-submit token, and a forged
Bearer header never falls back to the cookie. This flipped the pre-existing
baseline tests, which had pinned the opposite behaviour; plan finding **F10**
authorised that flip explicitly.

**A0.2 — error envelope and registry.** `apps/api/src/api/errors.py` (new) is
the single registry. `error.code` is a stable snake_case **string**,
`error.request_id` is always present and equals the `X-Request-ID` header,
`error.docs_url` is always present, the RFC 7807 `type` uses hyphens, the
legacy top-level `detail` is preserved, and SCIM is the one exemption
(RFC 7644 `application/scim+json`). Documented in
`docs/backend/Error-Codes.md` and `docs/backend/error-contract.md`.

**A0.3 — OpenAPI + SDK truth.** The committed spec is the **full enterprise
surface**, generated with `ENTERPRISE_ROUTES_ENABLED=1`
(`scripts/gen_openapi.py` → `pnpm gen:openapi`), then mirrored to
`docs/backend/openapi.yaml`. The TypeScript SDK types are generated from that
spec by `scripts/gen-sdk-types.mjs` (`--check` in CI). The wire format is
snake_case; only the Next.js client camelCases responses. The SDK is marked
private/unsupported rather than published (D-050).

**A0.4 — local enterprise profile + SCIM hardening.** `POST /scim/tokens` is
under the public `/scim` prefix but is **not** public: it is exempted from the
auth middleware by an **exact-path** exception (`/scim/tokens`), and it requires
an authenticated tenant admin. The tenant always comes from the authenticated
context; a supplied `tenant_id` must match or the call is `403`. The global
`SCIM_TOKEN` fallback is honoured only when `SCIM_TENANT_ID` is also set —
otherwise `401`. `/scim/v2/*` stays public to the product middleware. Also in
A0.4: `apps/api/scripts/seed_enterprise.py` (idempotent, sets `domain` +
`domain_verified_at`), `docker-compose.enterprise.yml`, `infra/keycloak/`,
`scripts/fetch_keycloak_saml_cert.py`, and the CI link check.

### 38.3 Train A — tenancy correctness

**A1 — tenant provisioning on signup.** `TenantProvisioner.provision_for_signup`
creates a **distinct personal tenant + default workspace + owner membership**
per signup, in one transaction; the shared `default` tenant is never reused.
An invited signup (`invitation_token` at signup) instead joins the **inviting**
tenant, consumes the invitation atomically, and writes the membership — no
personal tenant is created for it. This resolves **CH-02** at A1.

> **Consequence that rippled across the suite.** Every signup is now its own
> tenant, so any test that created a second account and then expected
> same-tenant behaviour had been asserting a cross-tenant scenario under a
> same-tenant name. Those tests were reconciled to use the invitation flow
> (`apps/api/tests/test_capability_authorization.py`,
> `apps/api/tests/security/test_stage3_zero_trust.py`,
> `apps/api/tests/security/test_tenant_zero_trust_gaps.py`,
> `apps/api/tests/test_connector_sod.py`,
> `apps/api/tests/test_organizations.py`).

**A2 — tenant-scoped invitations.** New `workspace_invitations` table
(migration `0072`), `services/workspace_invitation_service.py`, the
`WorkspaceInvitation` model, and the routes:

| Method | Path | Result |
|---|---|---|
| POST | `/api/v1/workspaces/{workspace_id}/invitations` | `202 {"status":"recorded","delivery":"sent"\|"pending"}` |
| GET | `/api/v1/workspaces/{workspace_id}/invitations` | `200` |
| DELETE | `/api/v1/workspaces/{workspace_id}/invitations/{invitation_id}` | `200` |
| POST | `/api/v1/workspaces/invitations/{token}/accept` | `200` / `400 invitation_invalid` / `403 invitation_tenant_mismatch` |
| POST | `/api/v1/workspaces/invitations/{token}/decline` | `200` |

The raw token is never stored — only its SHA-256 hash. Acceptance is
single-use (conditional UPDATE, `rowcount == 1`), time-bounded (7 days),
addressed to one email, and tenant-bound. Creation is tenant-scoped: a
workspace in another tenant is `404`, never `403`, so the endpoint is not an
existence oracle. `require_workspace_role("admin")` was added for this and
answers `404` for a foreign workspace.

> **Deviation from plan §6.2 (recorded).** The plan hinted at reusing an
> existing invitation table; Train A ships a **dedicated**
> `workspace_invitations` table instead, because the workspace invitation and
> the organization invitation have different lifecycles, different token
> semantics, and different tenant bindings.

> **Backward compatibility.** `POST /workspaces/{id}/invites` was restored as a
> **deprecated alias** (`202`, `include_in_schema=True`) that delegates to the
> new route, so existing clients do not get a `404`.

**A3 — SSO/SAML JIT tenant binding + replay cache.** New `SamlRequestCache`
model (migration `0074`), `services/saml_request_cache.py`,
`services/saml_identity.py`, `parse_response_envelope` /
`validate_request_binding`, and the `/saml/login` + `/saml/callback` routes.

* Tenant binding comes from the SAML config (`tenant_slug` / `tenant_id`) with
  an environment fallback. **No tenant → `503 sso_not_provisioned`**; there is
  no tenantless fallback.
* The address domain must match `Tenant.domain` **and**
  `Tenant.domain_verified_at` must be non-null, otherwise
  `403 sso_domain_not_verified`.
* An address that already exists in another tenant → `403
  identity_belongs_to_another_tenant`. Same tenant → normal login. Unknown →
  JIT provisioning (tenant, workspace, owner membership, and an
  `sso_jit_provisioned` audit event).
* The canonical `InResponseTo` is read from the **signed**
  `SubjectConfirmationData` and must agree with the unsigned response
  attribute; a response without `SubjectConfirmation` is rejected.
* `Destination` must equal the ACS URL exactly.
* `RelayState` is stored server-side at issue time; only relative paths or
  explicit `http(s)` URLs are accepted, and the callback returns the stored
  value in `X-SAML-Relay-State`.
* The one-time request cache (the minimal piece moved forward from C2) is
  persisted, consumed exactly once, and makes a replayed assertion
  `401 saml_replay_detected`.

**A4 — tenant status gate.** `services/tenant_status.py` (new) is the **single**
gate, used by `TenantMiddleware`, `auth_service.login`, and
`auth_service.refresh_token`. A suspended tenant cannot log in, refresh, or
call the API. An **unknown or unresolvable tenant counts as not active** — the
gate fails closed. A refresh denial rolls the rotation back, so a refused
refresh cannot consume the old token. The lifecycle endpoints
`/admin/tenants/{id}/suspend|restore` are exempt from the gate by exact path
and are audited (`tenant_suspended` / `tenant_restored` events). The error is
`403 tenant_suspended` with `details.tenant_id`.

**A5 — staged RLS completion.** See §38.4.

**A6 + T6 — tenant/user rate limiting.** Two tiers, deliberately:

| Tier | Middleware | Bucket identity | Purpose |
|---|---|---|---|
| Outer | `RateLimitMiddleware` | **client address only** | IP flood guard |
| Inner | `TenantRateLimitMiddleware` (added **before** `TenantMiddleware`, so it runs *after* it) | validated identity: `user:{id}`, `api_key:{hash}`, `ip:{addr}`, plus a per-tenant aggregate `tenant` | Per-caller and per-tenant budgets |

Bucket format is `rl:{tenant_id}:{scope}`. The API-key budget
(500/min, `settings.api_key_rate_limit`) is enforced by the **inner** limiter
through `APIKeyRateLimiter`, which accepts a `key_prefix` and buckets as
`rl:{tenant}:api_key:{hash}` (or `rl:apikey:{hash}` when the key carries no
tenant). The outer limiter no longer takes `api_key_rate_limit` and no longer
holds an `_api_key_limiter`. A Redis outage **fails open** and increments
`rate_limit_degraded_total`. The pre-auth branch that hashed any unverified
Bearer value is gone: a rotating Bearer value cannot mint a fresh login bucket.

**A7 — endpoint allowlists.** `POST /api/v1/auth/sso/{provider}` carries a
**narrow** CSRF exemption (`SSO_TOKEN_PATH_PATTERN`, POST only) and the SAML
callback is in `csrf.SKIP_PATHS`. `apps/api/tests/test_allowlist_agreement.py`
now declares a `PUBLIC_MUTATING_POSTURE` table that must stay in sync with the
route table **and** both allowlists; it covers signup, login, forgot, reset,
SAML callback, refresh, MFA verify, verify-email, resend-verification,
SSO token, and the Gmail webhook, and pins the exact status of each.

**A8 — role model (D-061).** `apps/api/src/api/roles.py` (new) is the single
role enum; `require_role` and `middleware/rbac.py` were rewritten to resolve
roles **per request** from `WorkspaceUser.role` (normalised for case). The
workspace owner is an implicit admin. A `roles` claim or `realm_access` in the
JWT **never** grants access. Migration `0071_workspace_role_normalization.py`
normalises the stored casing.

### 38.4 A5 — the RLS service-policy exposure, closed

**Measured inventory at head 0074** (`scripts/rls_using_true_inventory.py`,
against a real PostgreSQL 16): **18 tables** granted `vaeloom_app` an
unconditional `FOR ALL USING (true)` policy. Six were tenant-bearing:
`evaluation_records`, `model_registry`, `policy_registry`, `prompt_versions`,
`tool_registry`, `outbox_events`.

**Root cause.** The five registry tables carried narrow policies granted
`TO authenticated`, but the application connects as `vaeloom_app` — so no
narrow policy applied to the application role and the unconditional policy
did.

**The four staged migrations** (`0074 → 0075 → 0076 → 0077 → 0078`):

| Migration | Work |
|---|---|
| `0075` | Classify every table as `scoped \| relay \| public_by_design \| scopeless \| infrastructure`; write `public.rls_scope_classification` and `public.rls_scope_indexes_created` |
| `0076` | Backfill `tenant_id` from `workspace_id → workspaces.user_id → users.tenant_id` in 1000-row batches; write `public.rls_scope_backfill_report` |
| `0077` | Recreate `p_<t>_service` as `TO service_role, postgres` only; drop `p_<t>_tenant_isolation`; create `p_<t>_app_scope` `TO vaeloom_app, authenticated` keyed on `tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid`. `outbox_events` adds `OR current_setting('app.background_relay', true) = 'on'` |
| `0078` | **Raise** (not warn) on: an unconditional `vaeloom_app` policy on a tenant-bearing table; any public table without RLS + a policy; a missing/unconditional `p_tenants_select` that does not key on `app.tenant_id` / `app.lookup_slug`; a missing `p_<t>_app_scope` on the six target tables; a missing backfill-report row per table. Carries `_assert_chain_coverage` forward |

**Application side.** `database.background_relay_session` sets
`app.background_relay = 'on'` transaction-scoped (and commits/rolls back with
the transaction; a no-op on SQLite); `background_daemon._run_outbox_relay` was
switched to it; `event_service.publish_event` dual-writes
`tenant_id=resolved_tenant_id`; `outbox.record_outbox_event` falls back to
`TenantContext.get_tenant_id()`.

**Documentation.** `docs/security/RLS-SERVICE-POLICY-EXPOSURE.md` §7 now
describes the remediation and the residual accepted risk; the banner reads
"PARTIALLY REMEDIATED — tenant-bearing tables closed 2026-12-06 (A5, migrations
0075–0078)". `AGENTS.md` was updated to the measured head-0074 figure.

### 38.5 Verification ledger (measured in this session)

| Gate | Command | Result |
|---|---|---|
| A0.1 CSRF contract | `pytest apps/api/tests/security/test_csrf.py` | **21 passed** |
| A0.2 error envelope | `pytest apps/api/tests/test_error_envelope.py` | **passed** |
| A0.3 spec + SDK | `python scripts/gen_openapi.py` → `pnpm gen:sdk-types`; `scripts/gen-sdk-types.mjs --check` | **352 paths / 439 operations**, SDK in sync |
| A0.4 SCIM + profile | `pytest apps/api/tests/test_scim.py apps/api/tests/security/test_stage2_zero_trust.py` | **21 passed**, **36 passed** |
| A0.4 seed/docs/links | `pytest apps/api/tests/test_enterprise_profile_docs.py` | **11 passed**; `docker compose … config` exit 0; realm JSON parses |
| A1/A2 invitations | `pytest apps/api/tests/test_workspace_invitations.py` | **20 passed** |
| A3 SAML (unit) | `pytest apps/api/tests/test_saml_jit.py` | **22 passed** (110.47 s) |
| A3 SAML (combined) | SAML suites together | **37 passed** |
| A3 SAML (live PG) | `pytest apps/api/tests/test_saml_tenant_lookup_live_pg.py` | **3 passed** (2.61 s) |
| A3 + A5 live PG | both live suites | **12 passed** (9 + 3) |
| A4 tenant status | `pytest apps/api/tests/test_tenant_status_gate.py` | **10 passed** |
| A4 wide regression | scoped auth/tenancy suite | **151 passed** |
| A5 live proof | `pytest apps/api/tests/test_rls_scoped_app_role_live_pg.py` | **9 passed** |
| A5 unit proofs | `test_rls_scoped_migrations.py` + `test_rls_relay_application.py` | **20 passed** |
| A7 allowlists | `pytest apps/api/tests/test_allowlist_agreement.py` | **30 passed** |
| PG harness | `pytest apps/api/tests/test_verify_pg_migrations_script.py` | **60 tests** |
| **PG chain** | `pnpm verify:pg` | **VERIFICATION PASSED (9 steps)** |
| Frontend unit | `pnpm --filter @vaeloom/web test` | **89 suites / 1298 tests passed** (31.217 s) |
| Frontend types | `pnpm --filter @vaeloom/web typecheck` | exit 0 |
| Lint | `pnpm lint` | exit 0 |
| Organizations | `pytest apps/api/tests/test_organizations.py apps/api/tests/test_organization_tenant_isolation.py` | **14 passed** (80.02 s) |
| Organizations + enterprise + IAM + **full security suite** | same command, widened | **450 passed** (1654.76 s) |
| PDF path | `pytest apps/api/tests/test_overleaf_integration.py` | **4 passed** (after Chromium install) |
| Registry scope | `pytest apps/api/tests/test_muse_gate2_registry_scope.py` | **22 passed** (with the SSO + memory-isolation files) |
| Temporal API semantics | `pytest apps/api/tests/temporal/test_temporal_productionization.py` | **47 passed**, exit 0 |
| Static-dispatch regression | `pytest apps/api/tests/test_learning_consolidation.py apps/api/tests/test_react_loop_cards.py apps/api/tests/test_agentic_gaps_closure.py apps/api/tests/test_routing_engine_live.py` | **41 passed** |
| Live-provider isolation | `pytest apps/api/tests/test_overleaf_integration.py apps/api/tests/integration/module05/test_agent_llm_live.py` | **5 passed** (1 failed with the guard disabled — R13) |
| OpenAPI spec | `pytest apps/api/tests/test_openapi_spec.py` | **8 passed** (spec ↔ live app in sync) |
| SDK types | `pnpm check:sdk-types` | in sync |
| Doc links | `python scripts/check_doc_links.py` | exit 0 — 6 files, no new broken links (75 known baseline ignored) |
| **Full backend suite** | `run-gate-a-full-suite.ps1` — 8 serial chunks, `-o addopts=""` (no xdist) | **5512 passed, 91 skipped, 2 xfailed, 0 failed, 0 errors** (slowest chunk 1:48:34) |
| **Browser walkthrough** — boot, signup, dashboard | real browser against the local API (`pnpm dev:web` + local SQLite API) | landing → `/signup` → **201** → dashboard; Workspace Settings and Consent Scopes load with **zero 4xx/5xx** |
| **Browser walkthrough** — login round-trip | owner signs in through `/login` | **200** on `/auth/login`; **23** API calls, **0** failures; the dashboard renders |
| **Browser walkthrough** — sign out | account menu → "Log out" | `POST /auth/logout` **204**; the session marker is cleared; `/login` is shown |
| **Browser walkthrough** — A1/A2 invitation | the emailed link, followed as an anonymous visitor | the invitation page renders; "Create account to join" carries the token into signup; the invitee lands in the **owner's** workspace; **24** API calls, **0** failures |
| SQLite runtime compatibility | `pytest apps/api/tests/test_sqlite_runtime_compat.py apps/api/tests/test_sqlite_schema_bootstrap.py` | **9 passed** |
| Affected-suite regression (SQLite + invitations + gate + security) | one command, serial | **452 passed** |
| Middleware suite | `pytest apps/api/tests/middleware/` | **116 passed** |
| Frontend unit (after the invitation UI) | `pnpm --filter @vaeloom/web test` | **91 suites / 1308 tests passed** (28.078 s) |
| Frontend types (after the invitation UI) | `pnpm --filter @vaeloom/web typecheck` | exit 0 |
| F-A21 regression | `pytest apps/api/tests/middleware/test_workspace_access_membership.py` | **4 passed** (2 failed before the fix — R18) |
| F-A21 live re-verification | `GET /workspaces/{id}/invitations` as the owner against the running API | **200** with the accepted row (was **500** `MultipleResultsFound`) |
| Invitation acceptance, live | owner login → invitee login → `GET /workspaces` → `GET …/invitations` → 3 negative controls | same tenant ✔, one workspace ✔, accepted ✔, **400 / 404 / 400** on the controls |

### 38.6 Red-run proofs (fail-before / pass-after)

Every hardening item below was executed against the pre-fix code, observed
failing, then observed green after the fix. No expectation was edited to make a
test pass.

| # | What was broken | Red evidence | Green evidence |
|---|---|---|---|
| R1 | `add_member` accepted a user id from another tenant, and `GET /members` disclosed that user's name and email to the tenant | `POST …/members` → **201**; member list contained `probe_d27208ba@test.com` — **foreign email leaked: True** | `POST …/members` → **404 `not_found`**; the foreign id and email are absent from the member list |
| R2 | A non-existent user was answered **400** while a foreign user was answered **201** — a cross-tenant account oracle | **400** (unknown) vs **201** (foreign) | both **404 `not_found`** — identical answer, no oracle |
| R3 | An organization invitation was redeemable by an account in another tenant | **200 accepted** | **403 `invitation_tenant_mismatch`** |
| R4 | The workspace-admin fallback let a workspace owner in tenant B inherit owner authority over an organization in tenant A | **400** (the request reached the service instead of being refused at the authorization boundary) | **403 `forbidden`** at the boundary |
| R5 | `resolve_tenant`'s `tenant_id` branch read the tenant row before setting `app.tenant_id`; under `p_tenants_select` that read returns zero rows | live PG: **1 failed, 2 passed**; SQLite ordering test failed | live PG: **3 passed**; `test_saml_jit.py` **22 passed** |
| R6 | Pre-`0077` posture restored on `policy_registry` | live suite: **7 failed, 2 passed** | `0077` posture restored: **9 passed** |
| R7 | `cache_service.set` used `SETEX` with a zero TTL, which Redis rejects | `test_zero_ttl_does_not_use_setex` failed | passed; `SET` is used when the TTL is falsy |
| R8 | The test suite silently dialled the **remote Upstash Redis** from `apps/api/.env` | `isolate_redis` autouse fixture added; `REDIS_URL` / `REDIS__URL` / `RATE_LIMIT_REDIS_URL` and the matching settings are cleared | every test runs against the in-memory backend |
| R9 | `cache_service` fixture used `None` as the "no Redis" sentinel | `None` is a valid in-memory backend, so the fixture did not disable Redis | `_redis = False` (the real sentinel) |
| R10 | The `module05` integration fixture minted a `User.tenant_id` with no `Tenant` row, so A4's fail-closed gate answered `403 tenant_suspended` to every authenticated request | 4 module05 tests → **5 failed** (`403 tenant_suspended` where `201` was expected) | the fixture provisions a real `Tenant(status="ACTIVE")` → **9 passed** |
| R11 | The suite dialled the **live TypeSafe AI Jev gateway** from `test_routing_engine_live.py` because `apps/api/.env` supplies `JEV_API_KEY` | **FAILED** — the vendor answered `career.job.search`, the deterministic heuristic answers `career.resume.tailor` | the key is cleared by the autouse fixtures → the deterministic path is used → passed |
| R12 | `_try_react_loop`'s `has_llm` guard reads **six** key sources; the fixture cleared five, so `OLLAMA_API_KEY` from `.env` kept the ReAct ladder running in tests that assert the **static** dispatch path | `test_learning_consolidation.py` → **FAILED** (`TypeError: string indices must be integers` — the ReAct path returned `"Mock reply"` where the static path returns the resume sections) | all six sources cleared → **41 passed** across the four affected files |
| R13 | `monkeypatch.setattr` on the `llm_service` **singleton** restores a *bound method* as an **instance attribute** on undo, so the shadow outlived the test that created it; the root conftest's `monkeypatch.delattr` cleanup resurrected it again | guard disabled → `test_overleaf_integration.py` + `test_agent_llm_live.py` → **1 failed** (the live test silently called an earlier test's mock) | guard enabled → **5 passed** |
| R14 | The temporal API-semantics helper `_mint` minted JWTs for tenants that did not exist, so A4's gate answered `403 tenant_suspended` and masked the status each test asserts | chunk 0 → **10 failed** (`403` where `503` / `400` / `404` / `202` was expected) | `_mint` provisions and commits an ACTIVE tenant → **47 passed** |
| R15 | `set_config` was shimmed **only in the test conftests**; the running app's SQLite engine had no such function, so `TenantMiddleware` failed on the first request that bound a GUC | wiring disabled → `sqlite3.OperationalError: no such function: set_config`; in the browser: `POST /auth/signup` → **500** | `install_sqlite_function_shims()` wired into the runtime **and** migration engines → **5 passed**; in the browser: signup → **201** |
| R16 | 14 tables exist only in the Alembic chain (no ORM model), so `create_all` could not create them and the Alembic chain is skipped on SQLite | bootstrap disabled → `SIGNUP=201 CONSENT=500` with `sqlite3.OperationalError: (sqlite3.OperationalError) no such table: consent_records` | `ensure_sqlite_tables()` restored → `SIGNUP=201 CONSENT=200`, and the response carries the real consent record |
| R17 | The web middleware protected a path by **string prefix** (`pathname.startsWith('/workspace')`), so the public workspace-invitation page `/workspace-invite/…` was behind the auth redirect and an anonymous invitee following the emailed link landed on `/login` with the token lost | anonymous request to the invitation URL → **307 → /login** | segment-aware matcher (`pathname === prefix \|\| pathname.startsWith(prefix + '/')`) → the invitation page is reachable, `/workspace` and `/workspace/…` stay protected → **6 passed** |
| R18 | `check_user_workspace_access` outer-joins `workspace_users` and then demanded **exactly one** row, but the owner matches the `Workspace.user_id` branch once per membership — so the owner of a workspace with a second member got `MultipleResultsFound` → **500** on every workspace-scoped request | `test_workspace_access_membership.py` → **2 failed** (`sqlalchemy.exc.MultipleResultsFound`) | the check is an existence test (`res.first() is not None`) → **4 passed**; in the browser the owner's invitation list answers **200** instead of **500** |

### 38.7 Live end-to-end proof — Keycloak SAML

A disposable PostgreSQL 16 container (`vaeloom-pg-a5`, `127.0.0.1:5434`) and a
real Keycloak container (`vaeloom-keycloak`, `0.0.0.0:8080`) were started. The
enterprise tenant was seeded: `tenant_id=f4567c02-d763-43c7-b852-22ca1874e9c8`,
slug `acme`, workspace `b0ef0beb-5cee-4e40-b81f-64737731a916`, admin
`enterprise-admin@vaeloom.test`, `status=ACTIVE`, `domain=vaeloom.test`,
`domain_verified_at` non-null, `plan=enterprise`.

| Step | Observed |
|---|---|
| `GET /api/v1/auth/saml/login` | **302** to Keycloak |
| Keycloak login as `saml-user@vaeloom.test` / `saml-user` | signed `SAMLResponse` POSTed to the ACS URL |
| `POST /api/v1/auth/saml/callback` | **200** with an `AuthResponse` and a tenant-scoped JWT (`tenant_id = f4567c02-…`) |
| Database side effects | JIT user (`auth_provider=saml`, `email_verified=t`, `status=ACTIVE`); workspace "SAML's Workspace" with an `owner` membership; `sso_jit_provisioned` audit event; the `saml_request_cache` row consumed |
| Replay of the identical signed assertion | **401 `saml_replay_detected`**, full envelope (`request_id`, `docs_url`, RFC 7807 `type`, legacy `detail`) |
| `SAML_TENANT_ID` binding instead of the slug | **200**, JWT `tenant_id = f4567c02-d763-43c7-b852-22ca1874e9c8` |

The replay and the id-binding were re-proved **after** the RLS tenant-lookup
fix.

### 38.8 Defects found during Gate A verification

| # | Defect | Severity | Disposition |
|---|---|---|---|
| F-A1 | `OrganizationService.add_member` accepted a user id from another tenant; `GET /organizations/{id}/members` then disclosed that user's display name and email to the tenant | **P0** (cross-tenant PII disclosure) | **Fixed in Gate A** — `add_member` refuses a foreign user with `404 not_found`; `accept_invitation` refuses a cross-tenant redeemer with `403 invitation_tenant_mismatch`; the workspace-admin fallback is scoped to the organization's tenant. New suite: `apps/api/tests/test_organization_tenant_isolation.py` (4 tests) |
| F-A2 | `resolve_tenant`'s `tenant_id` branch read a tenant row without setting the `app.tenant_id` scope, so under `p_tenants_select` it read zero rows | **P1** (SAML login by tenant id failed closed with a misleading `503`) | **Fixed in Gate A** — `services/saml_identity.py`; covered by `test_saml_jit.py::TestTenantLookupIsScopedBeforeItReads` (2) and `test_saml_tenant_lookup_live_pg.py` (3) |
| F-A3 | The workspace-admin fallback in `check_org_permission` / `require_org_permission` queried `workspace_users` by `user_id` alone, so a workspace administrator in tenant B inherited owner authority over an organization in tenant A | **P1** (latent privilege inference; the tenant filter was the backstop) | **Fixed in Gate A** — the fallback now joins `Workspace → User` and requires the workspace owner to be in the organization's tenant |
| F-A4 | `cache_service.set` used `SETEX` with a zero TTL, which Redis rejects | P2 | **Fixed** — plain `SET` when the TTL is falsy; regression test added |
| F-A5 | The test suite silently used the **remote Upstash Redis** configured in `apps/api/.env` | P2 (test hermeticity + a shared counter namespace) | **Fixed** — autouse `isolate_redis` fixture |
| F-A6 | `POST /workspaces/{id}/invites` (the pre-A2 route) was removed, breaking existing clients with a `404` | P2 (backward compatibility) | **Fixed** — restored as a deprecated `202` alias delegating to the new route |
| F-A7 | `onboarding_service` skipped recording the `WORKSPACE` onboarding step when the state already pointed at the invited workspace — so exactly the invited users never got it | P2 | **Fixed** — the step is now recorded; regression test `test_invited_signup_records_the_workspace_onboarding_step` |
| F-A8 | The CSRF suite pinned the pre-A0.1 behaviour (bearer writes were challenged) | P2 (a stale expectation, not a defect) | **Replaced** by the A0.1 contract suite (21 tests) |
| F-A9 | `dr_drill_runner.py` expected alembic head `0070` | P3 | **Fixed** → `0078` |
| F-A10 | `auth_context` in `tests/audit/test_agent_01_orchestrator_e2e.py` minted tokens for a non-existent tenant, which A4's gate correctly refuses | P3 (test fixture) | **Fixed** — the fixture provisions a real `Tenant(status="ACTIVE")` and a `User` |
| F-A11 | `tests/integration/module05/conftest.py::authenticated_context` minted a `User.tenant_id` with no `Tenant` row, so A4's fail-closed gate answered `403 tenant_suspended` to every authenticated request in the module05 suites | P2 (test fixture — 18 tests across 6 files) | **Fixed** — the fixture provisions a real `Tenant(status="ACTIVE")`, mirroring the audit fixture |
| F-A12 | `tests/temporal/test_temporal_productionization.py::_mint` minted JWTs for tenants that did not exist, so the same A4 gate answered `403 tenant_suspended` and masked the status each of the 10 API-semantics tests asserts (`503` / `400` / `404` / `202`) | P2 (test fixture — 10 tests) | **Fixed** — `_mint` now provisions and commits an ACTIVE tenant |
| F-A13 | The suite made a **live network call to `api.typesafe.ai`** from `test_routing_engine_live.py`, because `apps/api/.env` supplies `JEV_API_KEY`. The vendor answered `career.job.search`; the deterministic heuristic CI exercises answers `career.resume.tailor`. The test therefore flipped with the local environment, not with the code | P2 (test hermeticity) | **Fixed** — the autouse fixtures clear `settings.jev_api_key`, `JEV_API_KEY` and the singleton's `api_key`, so the deterministic fallback is used. A test that genuinely wants the live gateway is marked `live_provider` |
| F-A14 | The autouse `mock_llm` cleared only **five** of the **six** key sources `_try_react_loop`'s `has_llm` guard reads. `apps/api/.env` supplies `OLLAMA_API_KEY`, so the ReAct ladder ran in tests that assert the **static** dispatch path — and returned `"Mock reply"` where the static path returns structured resume sections | P2 (test hermeticity) | **Fixed** — all six sources are cleared in the three conftests that define `mock_llm` |
| F-A15 | `monkeypatch.setattr` on the `llm_service` **singleton** restores a *bound method* as an **instance attribute** on undo, so the shadow outlived the test that created it and silently replaced the real provider with a mock. The root conftest's `monkeypatch.delattr` cleanup made it worse — `delattr` also restores, so it resurrected the shadow at the end of the very test that removed it | **P1** (cross-test contamination; it broke the `live_provider` suite `test_agent_llm_live.py` and could mask any later test in the same process) | **Fixed** — `_clear_llm_singleton_shadows()` pops the shadows with a plain `dict.pop`, so nothing restores them. It is called from a **uniquely named** autouse fixture in the root conftest, because the integration and security conftests each define their own `mock_llm` and the closest conftest wins — a guard implemented inside the root `mock_llm` would never have run for those suites. The live test now also uses `monkeypatch` for its `settings` mutations, which previously leaked into every later test in the process |
| F-A16 | `apps/api/.env` supplies `SSO_PROVIDERS` with real Google and Microsoft OAuth client credentials, so `test_sso_provider_config_empty` — which asserts the *default* — failed on any workstation carrying the file | P2 (test hermeticity) | **Fixed** — the test clears `SSO_PROVIDERS` before constructing `Settings()` |
| F-A17 | `test_muse_gate2_registry_scope.py` asserted the *same-tenant* registry semantics using two standalone signups — which, since A1 provisions a personal tenant per signup, are now genuinely **cross-tenant**. The file's own docstring recorded that it could not reach a cross-tenant actor | P2 (a stale expectation, not a defect) | **Replaced** — the file now asserts the cross-tenant denial (`404`) *and* the same-tenant member control, the latter through the real workspace-invitation flow, so both dimensions are covered and neither is masked |
| F-A18 | `test_zt_master_probes.py::test_master_memory_isolation` expected `403` for a cross-tenant memory read | P2 (a stale expectation, not a defect) | **Updated** to `404`, matching the rule the memory suites already document: a cross-tenant resource is reported as *not found*, never forbidden, so the endpoint is not a cross-tenant existence oracle |
| F-A19 | The running app's SQLite engine had **no `set_config` function** — the shim existed only in the test conftests — so `TenantMiddleware` raised `no such function: set_config` and **signup returned 500** | **P1** (the local app could not create an account at all) | **Fixed in Gate A** — `sqlite_compat.install_sqlite_function_shims()` registers `set_config` (no-op, returns its value), `cosine_distance`, and the `app_tenant_for_workspace` resolver; it is wired into the **runtime and migration** engines. `apps/api/tests/test_sqlite_runtime_compat.py` (5 tests) |
| F-A20 | 14 tables exist only in the Alembic chain (no ORM model), so `create_all` could not create them and the chain is skipped on SQLite — `GET /consent/me` answered **500 `no such table: consent_records`** | **P1** (half the authenticated surface 500s on the documented local-boot path) | **Fixed in Gate A** — `api/sqlite_schema.py` holds `SQLITE_ONLY_TABLE_DDL` for the 14 tables and `ensure_sqlite_tables()` runs from the lifespan; a drift guard fails if the list and the Alembic chain disagree. `apps/api/tests/test_sqlite_schema_bootstrap.py` (4 tests) |
| F-A21 | `check_user_workspace_access` outer-joins `workspace_users` and then required **exactly one** row, but the owner matches the `Workspace.user_id` branch once per membership — so the owner of any workspace with a second member got `MultipleResultsFound` → **500** on every workspace-scoped request | **P1** (the owner is locked out of their own workspace by the act of inviting someone) | **Fixed in Gate A** — the check is an existence test (`res.first() is not None`). `apps/api/tests/middleware/test_workspace_access_membership.py` (4 tests, including the stranger negative control) |
| F-A22 | The workspace-invitation email pointed at `/invite/{token}` — the **organization** invitation page, whose accept endpoint is a different resource. A workspace token sent there was rejected by the only endpoint it reached | **P1** (the emailed invitation could not be completed) | **Fixed in Gate A** — workspace invitations use `/invite-workspace/{token}`, which has its own page and calls `POST /workspaces/invitations/{token}/accept` |
| F-A23 | The dev/mock email provider logged only a **200-character body preview**, which cut the invitation link mid-token; the local flow was impossible to complete and the token was unusable | P2 (local dev) | **Fixed** — outside production the full body is logged; in production the preview stays short, so no live token reaches the log |
| F-A24 | **A1/A2 had no web UI at all**: no page created or listed invitations, the signup form could not carry a token, and the org invite page could not accept a workspace invitation. The feature existed only as an API | P2 (a feature gap in the approved scope, found only by using the app) | **Closed in Gate A** — `/invite-workspace/[token]` (accept, or create an account with the token), the signup form reads `?invitation_token=…` and forwards it, and the client sends `invitation_token` on signup. `apps/web/src/app/invite-workspace/[token]/__tests__/invitationFlow.test.tsx` (4 tests) |
| F-A25 | The web middleware protected a path by **string prefix** (`pathname.startsWith('/workspace')`), so the public `/workspace-invite/…` page was behind the auth redirect: an anonymous invitee following the emailed link landed on `/login` and lost the token | P2 | **Fixed** — the prefix match is segment-aware (`pathname === prefix \|\| pathname.startsWith(prefix + '/')`), extracted to `apps/web/src/lib/protected-routes.ts` so it is unit-testable. `apps/web/src/__tests__/protectedRoutes.test.ts` (6 tests) |

### 38.9 Decisions taken at Gate A

| # | Decision | Classification | Rationale | Rejected |
|---|---|---|---|---|
| D-062 | An organization membership is a **tenant-scoped edge**: a `user_id` from another tenant is answered exactly like an unknown id (`404 not_found`), and an organization invitation is bound to a tenant (`403 invitation_tenant_mismatch`) | Mechanical | The member list publishes every member's name and email; accepting a foreign id was a cross-tenant PII disclosure, and `403` would have been an account-existence oracle | 403 for a foreign id; allowing the write |
| D-063 | The workspace-admin fallback is scoped to the **organization's tenant** | Mechanical | An unscoped `workspace_users` lookup let a workspace administrator in tenant B inherit owner authority over an organization in tenant A | Tenant-wide fallback |
| D-064 | **CH-02 resolved at A1**: every signup gets its own personal tenant; an invited signup joins the inviting tenant | Mechanical (gate default) | A shared `default` tenant makes every tenant feature a retrofit and makes cross-tenant semantics untestable | Domain-matched join |
| D-065 | Organization invitation acceptance is **not** a JIT-adoption path | Mechanical | Moving an account between tenants at acceptance time is a larger, unaudited change; the workspace invitation is the adoption path | Adopting the account into the tenant |
| D-066 | A **workspace** invitation has its own public page (`/invite-workspace/{token}`), separate from the organization invitation page (`/invite/{token}`) | Mechanical | They are different resources with different accept endpoints; one page cannot serve both without guessing which endpoint to call | Reusing the organization page for workspace tokens |
| D-067 | **Presenting a valid invitation token at signup *is* the acceptance**; the accept endpoint is for accounts that already exist | Mechanical | A new invitee has no session to authenticate with, so an accept-only flow would strand them. The server remains the only authority on the token | A separate pre-signup "claim token" step |
| D-068 | `check_user_workspace_access` is an **existence** test, not a single-row fetch | Mechanical | The join to `workspace_users` legitimately returns one row per membership; demanding one row made the owner of a multi-member workspace a 500 | `DISTINCT` + `scalar_one_or_none`; treating duplicates as an error |
| D-069 | The dev/mock email provider logs the **full body** outside production, and a short preview in production | Mechanical | The preview truncated the invitation link mid-token, which made the local flow impossible to complete — and a live token must never reach a production log | Logging the full body unconditionally |

### 38.10 Open items carried into Train B

* **The remaining acceptance gap is Train B itself** — password policy, MFA
  lifecycle, lockout, reset, email verification, session policy, the
  `auth_events` ledger, and passwordless. None of it is in Gate A's scope.
* `apps/api/tests/test_auth_service.py` emits
  `RuntimeWarning: coroutine … never awaited` at
  `tenant_provisioning.py:188` / `auth_service.py:222` / `:580` under the mock
  DB. The suites pass; the warning is a test-harness artefact, not a product
  defect, and is tracked for Train B.
* The enterprise routers are real but thin; the nine phantom enterprise docs
  were corrected, but several enterprise workflows remain stubs.
* **The suite's hermeticity is now enforced by fixtures, not by a clean
  machine.** Five separate local-environment dependencies were found during
  the final full-suite pass (F-A13, F-A14, F-A15, F-A16 and the `isolate_redis`
  fixture). Each is now neutralised by an autouse fixture, but the underlying
  `.env` entries should be moved out of the repository tree — otherwise a
  future fixture that reads a new provider key can silently re-open the same
  class of hole. §38.11 lists them.
* The `llm_service` singleton shadow hazard (F-A15) is fixed in the test
  harness, but the same hazard exists for any other module-level singleton
  that a test patches on the *instance*. A future hardening pass should grep
  for `monkeypatch.setattr("<module>.<singleton>.<method>", …)` and route it
  through the same guard.
* **The browser walkthrough ran on SQLite, which has no RLS.** The tenant
  isolation the walkthrough shows is application-level scoping only. A
  browser walkthrough against PostgreSQL — proving that a cross-tenant read
  is empty in the *browser*, not only in the API suite — is carried into
  Train B.
* **The dev/mock email provider now logs the full body outside production**
  (D-069). That is what makes the local invitation flow completable, but it
  means a local run writes invitation tokens into `walk-api.log`. The log
  file is local-only and git-ignored; a shared machine should point
  `SMTP_HOST` at a real sink instead of using the mock.
* The invitation **email** is the only delivery channel today. There is no UI
  to create or list invitations yet (the API is complete and exercised), and
  no in-app inbox for invitations that were created but whose email failed.
  A resend action and an invitation dashboard belong to Train C.

### 38.11 Operator-visible security exposures (not product defects)

These are properties of the **developer's local machine**, not of the code.
They were found while verifying the suite and are reported here because they
are load-bearing for anyone re-running this evidence:

1. **`apps/api/.env` contains a remote Supabase connection string.**
   `DATABASE__URL`, `DATABASE_URL`, `VAELOOM_TARGET_URL` and
   `DATABASE_MIGRATION__URL` all point at a hosted pooler
   (`<redacted-remote-host>`). `apps/api/alembic/env.py` loads the
   file with `load_dotenv(override=False)`, so a **process** environment
   variable wins — but a command that forgets to set one will target the remote
   database. The remote-DDL guard refuses to migrate it unless
   `ALLOW_REMOTE_DDL=1` is exported, and that variable must never be set.
   Every command in this evidence sets `DATABASE__URL` and
   `DATABASE_MIGRATION__URL` explicitly, and the PostgreSQL runs set
   `VAELOOM_TARGET_URL` to the disposable container.
2. **`apps/api/.env` contains a remote Upstash Redis**
   (`<redacted-remote-host>:6379`) reachable through
   `settings.redis__url`. The suite was silently writing to it (and sharing
   rate-limit counters) until the `isolate_redis` fixture landed. The
   `.env` entry should be removed or pointed at a local Redis.
3. **`npx` is broken in this environment.** Use
   `pnpm --filter @vaeloom/web …` instead.
4. **`apps/api/.env` contains a live `JEV_API_KEY`** (108 characters). It made
   the suite call the external TypeSafe AI gateway
   (`https://api.typesafe.ai/v1/systemone`) from a test that is *not* marked
   `live_provider`, so a test outcome depended on which model the vendor
   served that minute. The autouse fixtures now clear the key; the key itself
   should still leave the file (or move to a secret store), because the
   `live_provider` suite still consumes it.
5. **`apps/api/.env` contains `SSO_PROVIDERS` with real Google and Microsoft
   OAuth `client_id` + `client_secret` pairs.** A test that asserts the empty
   default failed because of it. These credentials are handed to every test
   process and to any command run from this checkout.
6. **`apps/api/.env` (and the repo-root `.env`) also supply `OLLAMA_API_KEY`
   and `LLM_API_KEY`** (a `gsk_…` key), and set `AGENT_REACT_ENABLED=1`.
   `_try_react_loop`'s `has_llm` guard reads six key sources, so any local
   `.env` carrying an Ollama key silently switches the agent ladder into
   ReAct mode for tests that assert the static path — which is exactly how
   F-A14 presented.

> None of 4–6 are product defects: the product code never reads them outside
> an explicitly live-provider path. They are listed because they change what
> the suite measures, and because they are credentials sitting in a file that
> is inside the repository tree.

### 38.12 Browser walkthrough — the app itself, not the suite

A passing test suite is not evidence that the product works. This section is
the evidence that the **browser** works: the real Next.js app on `:3000`
against the real FastAPI app on `:8000`, driven through a real browser, with
every network response inspected.

The local API was booted with every remote endpoint the checked-in
`apps/api/.env` names neutralised (Supabase, Upstash Redis, the JEV gateway,
the OAuth providers, the LLM keys) and every database variable pinned to a
throwaway SQLite file. `ALLOW_REMOTE_DDL` was never set and the remote
database was never contacted.

| Journey | What happened |
|---|---|
| Landing page | Renders. The only console/network errors are a benign beacon to `https://analytics.vaeloom.app/vitals` (`ERR_NAME_NOT_RESOLVED`) — non-functional |
| Signup | **201**; a personal tenant + personal workspace are provisioned; the dashboard loads with **zero 4xx/5xx** |
| Workspace Settings | Loads; the Consent Scopes panel renders the **real** consent record (`Consent version: v1 — Granted at signup, revocable anytime`) |
| Login round-trip | `POST /auth/login` → **200**; **23** API calls on the dashboard, **0** failures |
| Sign out | `POST /auth/logout` → **204**; the session marker is cleared; `/login` is shown |
| A1/A2 invitation | The emailed link renders for an **anonymous** visitor; "Create account to join" carries the token into signup; the signup shows "You have been invited"; the invitee lands in the **owner's** workspace; **24** API calls, **0** failures |

The invitation journey was then checked at the API level against the same
running app:

| Check | Result |
|---|---|
| Invitee `tenant_id` | **identical** to the owner's tenant (`7c4838a3-…`) — the invited account did **not** get a personal tenant |
| Invitee workspace list | exactly one workspace: the **owner's** |
| The invitation row | consumed by the signup (`status = accepted`, `accepted_at` set) |
| The owner's invitation list (`GET /workspaces/{id}/invitations`) | **200** with the accepted row — it answered **500** before the F-A21 fix (`MultipleResultsFound`) |
| **Negative control** — reuse the consumed token | **400 `invitation_invalid`** |
| **Negative control** — a stranger in another tenant reads the owner's workspace | **404** (no cross-tenant existence oracle) |
| **Negative control** — a stranger accepts the invitation | **400 `invitation_invalid`** |

**What the walkthrough changed.** Five defects existed that no test suite
caught, because the suite exercises the service layer and the browser
exercises the middleware, the router, the email body and the route matcher:

* the app could not sign anyone up (F-A19) and 500s on half the
  authenticated surface (F-A20) — both were SQLite-runtime gaps;
* the owner of a workspace with a second member got a 500 (F-A21);
* the emailed workspace invitation pointed at the **organization** invitation
  page (F-A22) and its token was truncated by the log preview (F-A23);
* A1/A2 had no web UI at all (F-A24), and the page it needed was behind the
  auth redirect because of a string-prefix match (F-A25).

Each is fixed, each has a red-run proof (R15–R18), and each is re-verified in
the browser or in a targeted suite.

**One honest caveat.** The walkthrough ran against **SQLite**, which has no
row-level security. The RLS behaviour in §38.4 is therefore evidenced by the
live PostgreSQL suites (`test_rls_scoped_app_role_live_pg.py`, 9 passed) and
by `pnpm verify:pg` (9 steps), **not** by this walkthrough. A browser
walkthrough against PostgreSQL is carried into Train B.

### 38.13 Gate A verdict

**Gate A: PASS.** Every acceptance criterion in §4 for Gate A is met and
evidenced above, with fail-before / pass-after proof for each hardening item
and a live end-to-end SAML round-trip against real PostgreSQL and a real
IdP.

**Full-suite result: 5512 passed, 91 skipped, 2 xfailed, 0 failed, 0
errors.** The first full-suite pass surfaced 37 failures; all 37 were
triaged to a root cause, fixed, and re-verified (F-A11…F-A18, R10…R14).
No expectation was edited to make a test green: the two stale expectations
(F-A17, F-A18) were rewritten to assert the *post-A1* rule explicitly, with
the cross-tenant dimension **added** alongside the same-tenant control
rather than removed.

**Browser result (§38.12): the app works.** Signup → dashboard → settings →
consent → login → sign out → the full A1/A2 invitation journey, with **zero
4xx/5xx** on the happy paths and the documented negative controls answering
**404 / 400 / 400**. The walkthrough found five defects the suite could not
see (F-A19…F-A21, F-A24, F-A25) plus two invitation-flow defects (F-A22,
F-A23); all seven are fixed and re-verified.

**Stop condition honoured: Train B has not been started.** The next action is
the Gate A review decision, not Train B work.

---

