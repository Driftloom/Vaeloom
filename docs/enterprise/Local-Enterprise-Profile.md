# Local enterprise profile

> **Purpose:** Run the enterprise API surface, SCIM provisioning, and a local
> SAML IdP on one machine, end to end.
> **Status:** Verified end to end on 2026-12-06 (Gate A). The Keycloak overlay
> boots, the realm imports, and a browser-driven SAML round-trip returns a
> tenant-scoped JWT. A replayed assertion is refused with
> `401 saml_replay_detected`. The **app** was also walked through in a real
> browser (§5): signup → dashboard → settings → consent → login → log out →
> the full A1/A2 invitation journey, with zero 4xx/5xx on the happy paths and
> the documented negative controls answering 404 / 400 / 400. The walkthrough
> below is the same one that was executed, including the failure modes it
> documents.

The committed OpenAPI spec describes the **enterprise surface** (352 paths),
which is mounted only when `ENTERPRISE_ROUTES_ENABLED=1`. The default API
process mounts fewer paths. This profile turns the enterprise routers on and
gives you the fixtures they need.

Everything below runs from the repository root on Windows PowerShell. On
macOS/Linux, replace `$env:NAME = 'value'` with `export NAME=value`.

---

## 1. Start the API with enterprise routes

Generate per-machine secrets; never reuse the values below outside a
throwaway local database.

```powershell
$env:JWT_SECRET="local-enterprise-jwt-secret-32-chars-min!"
$env:ENCRYPTION_KEY="local-enterprise-encryption-key-32b="
$env:DATABASE__URL="sqlite+aiosqlite:///./enterprise.db"
$env:LLM_API_KEY="mock-key"
$env:OTEL_SDK_DISABLED="true"
$env:ENTERPRISE_ROUTES_ENABLED="1"

uv run --project apps/api python -m uvicorn api.main:app --host 0.0.0.0 --port 8000
```

`ENTERPRISE_ROUTES_ENABLED=1` adds these routers:

| Mount               | Router                  |
| ------------------- | ----------------------- |
| `/api/v1/billing`   | `routers/billing.py`    |
| `/api/v1/plugins`   | `routers/plugins.py`    |
| `/api/v1/analytics` | `routers/analytics.py`  |
| `/api/v1/audit`     | `routers/audit.py`      |
| `/api/v1/iam`       | `routers/iam.py`        |
| `/api/v1/recommendations` | `routers/recommendations.py` |
| `/api/v1/webhooks`  | `routers/webhooks.py`   |
| `/admin`            | `routers/admin_console.py` |
| `/scim`             | `routers/scim.py`       |
| `/api/v1/feature-flags` | `routers/feature_flags.py` |

The flag is read once at import time (`config.py` → `main.py`), so restart the
process after changing it.

---

## 2. Seed a tenant, admin, workspace, and SCIM token

`apps/api/scripts/seed_enterprise.py` writes real rows through the ORM. It
refuses a non-local database unless `ALLOW_REMOTE_SEED=1` is set, because it
creates an account with a documented default password.

```powershell
$env:DATABASE__URL="sqlite+aiosqlite:///./enterprise.db"
uv run --project apps/api python apps/api/scripts/seed_enterprise.py `
  --email saml-user@vaeloom.test
```

It prints JSON once:

```json
{
  "tenant_id": "…",
  "tenant_slug": "acme",
  "workspace_id": "…",
  "admin_email": "saml-user@vaeloom.test",
  "admin_password": "enterprise1234",
  "scim_token": "scim_…"
}
```

The raw SCIM token is shown **once**; only its SHA-256 hash is stored. Re-running
the script is idempotent for the tenant, user, workspace, and membership, and
mints a new token each time (the earlier raw value cannot be recovered).

Use `--password` to override the default, and `--reset-password` to replace the
hash of an existing user. The default password exists only so the local profile
is reproducible.

---

## 3. Exercise SCIM 2.0

SCIM clients authenticate with the token, not a user JWT:

```powershell
$env:SCIM_TOKEN="scim_…"   # from the seed output

curl.exe -s http://localhost:8000/scim/v2/Users `
  -H "Authorization: Bearer $env:SCIM_TOKEN" `
  -H "Accept: application/scim+json"
```

Create a user (SCIM 2.0 wire format):

```powershell
curl.exe -s -X POST http://localhost:8000/scim/v2/Users `
  -H "Authorization: Bearer $env:SCIM_TOKEN" `
  -H "Content-Type: application/scim+json" `
  -d '{\"schemas\":[\"urn:ietf:params:scim:schemas:core:2.0:User\"],\"userName\":\"new-hire@vaeloom.test\",\"name\":{\"givenName\":\"New\",\"familyName\":\"Hire\"},\"emails\":[{\"value\":\"new-hire@vaeloom.test\",\"primary\":true}],\"active\":true}'
```

SCIM responses use RFC 7644 `application/scim+json` and its error shape
(`schemas`, `detail`, `status`, optional `scimType`), not the product error
envelope.

### Mint a token over the API

`POST /scim/tokens` sits under the public `/scim` prefix but is **not** public:
it requires an authenticated tenant admin, and the tenant always comes from the
authenticated context. A `tenant_id` query parameter is accepted for
compatibility but must equal the caller's tenant (otherwise `403
scim_token_forbidden`).

```powershell
# 1. Log in as the seeded admin. A body client gets tokens in the response.
$login = Invoke-RestMethod -Method Post http://localhost:8000/api/v1/auth/login `
  -ContentType 'application/json' `
  -Body '{"email":"saml-user@vaeloom.test","password":"enterprise1234"}'

# 2. Mint a tenant-scoped SCIM token (Bearer JWT, so CSRF does not apply).
Invoke-RestMethod -Method Post "http://localhost:8000/scim/tokens?name=Okta" `
  -Headers @{ Authorization = "Bearer $($login.access_token)" }
```

The response contains `token` once:

```json
{ "id": "…", "tenant_id": "…", "token": "scim_…", "name": "Okta" }
```

Token resolution order in `services/scim.py`:

1. A per-tenant `tenant_scim_tokens` row whose SHA-256 hash matches and which is
   not revoked. This wins.
2. The global `SCIM_TOKEN` environment variable, **only** when `SCIM_TENANT_ID`
   is also set. A global token without a bound tenant returns `401`.

`/scim/tokens` requires the `admin` role, resolved per request from workspace
membership (`roles.py`), not from JWT claims. The seed script creates that
membership.

---

## 4. Run a local Keycloak SAML IdP

Keycloak is used here as a **SAML 2.0 IdP**, not as a generic OIDC provider.
The SSO factory only resolves `google`, `microsoft`, and `saml`
(`services/sso.py`), so pointing Vaeloom at a Keycloak OIDC realm is not a
supported path yet.

### Start Keycloak

```powershell
docker compose -f docker-compose.yml -f docker-compose.enterprise.yml up -d keycloak
```

The overlay imports `infra/keycloak/vaeloom-realm.json` on first boot:

| Setting | Value |
| ------- | ----- |
| Console | <http://localhost:8080> (`admin` / `admin`) |
| Realm   | `vaeloom` |
| Test user | `saml-user@vaeloom.test` / `saml-user` |
| SP client ID | `http://localhost:8000/api/v1/auth/saml/metadata` |
| ACS URL | `http://localhost:8000/api/v1/auth/saml/callback` |

Realm import happens once. After editing the JSON, remove the container
(`docker compose ... rm -f keycloak`) and start it again.

> **Verification note:** the overlay and realm JSON are committed and the
> merged Compose file validates (`docker compose ... config --quiet`). The
> realm import and the login round-trip were executed on 2026-12-06 against a
> disposable PostgreSQL 16 container and a real browser: `/api/v1/auth/saml/login`
> redirected to Keycloak, Keycloak posted a signed assertion to the ACS URL, and
> the callback answered `200` with a JWT whose `tenant_id` was the seeded tenant.
> The database side effects were checked directly — a JIT user
> (`auth_provider=saml`, `email_verified=t`, `status=ACTIVE`), its workspace
> with an `owner` membership, an `sso_jit_provisioned` audit event, and a
> consumed `saml_request_cache` row. Replaying the identical signed assertion
> returned `401 saml_replay_detected` with the standard error envelope.

### Fetch the realm signing certificate

Keycloak generates its signing key on first boot, so the certificate cannot be
committed. Fetch it from the realm SAML descriptor:

```powershell
python scripts/fetch_keycloak_saml_cert.py --write .keycloak-saml-cert.pem
```

### Configure the API

Restart the API with the SAML settings. The IdP SSO URL is the realm's
HTTP-Redirect endpoint; the issuer is the realm URL.

```powershell
$env:SAML_IDP_SSO_URL="http://localhost:8080/realms/vaeloom/protocol/saml"
$env:SAML_ISSUER="http://localhost:8080/realms/vaeloom"
$env:SAML_IDP_CERTIFICATE=(Get-Content -Raw .keycloak-saml-cert.pem)
$env:SAML_TENANT_SLUG="acme"   # must match the seeded tenant
```

The SP entity ID and ACS URL default from the request base URL, so
`http://localhost:8000/api/v1/auth/saml/metadata` matches the Keycloak client.
If you run the API on another host/port, either add an `sso_providers.saml`
entry with `sp_base_url`/`sp_entity_id`, or edit the Keycloak client to match.
The assertion's `Destination` must equal the ACS URL exactly; a mismatch is
rejected before any identity is resolved.

### Sign in

1. Open <http://localhost:8000/api/v1/auth/saml/login>.
2. Keycloak asks for credentials; use `saml-user@vaeloom.test` / `saml-user`.
3. Keycloak POSTs the signed assertion to the ACS URL.
4. The API verifies the signature, requires `InResponseTo` to match the
   one-time request it issued, checks `Destination`, and consumes the request
   id once. A replayed response is `401 saml_replay_detected`.
5. The tenant comes from `SAML_TENANT_SLUG`/`SAML_TENANT_ID` (or
   `sso_providers.saml.tenant_slug`). The address domain must be listed on the
   tenant **and** `tenants.domain_verified_at` must be set, otherwise the
   callback is `403 sso_domain_not_verified`. No tenant binding is
   `503 sso_not_provisioned`; there is no tenantless fallback.

Seed the admin with `--email saml-user@vaeloom.test` if you want the SAML login
to land on the seeded tenant. The seed script records
`--tenant-domain` (default: the email's domain) and marks it verified for this
local profile. A **new** address in that domain is provisioned JIT inside the
tenant with its own workspace and `owner` membership, and an
`sso_jit_provisioned` audit event is written. An address that already exists in
a different tenant is `403 identity_belongs_to_another_tenant`; SSO never links
accounts across tenants by email.

Unsigned assertions are rejected. `SAML_ALLOW_UNSIGNED=1` exists for narrow
local debugging and must never be set on a shared or deployed environment.

### Tenant binding modes

Both bindings were exercised on 2026-12-06 and both return the same
tenant-scoped JWT:

| Binding | Setting | Notes |
| ------- | ------- | ----- |
| By slug | `SAML_TENANT_SLUG=acme` | The default; the slug is resolved through the `app.lookup_slug` session scope. |
| By id   | `SAML_TENANT_ID=f4567c02-…` | The id is resolved through the `app.tenant_id` session scope. |

> **PostgreSQL only.** `p_tenants_select` admits a tenant row only when the
> session names it (`app.tenant_id` or `app.lookup_slug`), so the SAML tenant
> lookup has to set that scope **before** it reads the row. A lookup that reads
> the tenant first returns zero rows and the login fails with
> `sso_not_provisioned` — the same code a genuinely unbound tenant returns, so
> the two are indistinguishable from the outside. This was a real defect
> (Gate A) and is now covered by
> `apps/api/tests/test_saml_tenant_lookup_live_pg.py`, which runs against
> PostgreSQL only.

---

## 5. Browser walkthrough — the app itself, not the suite

A green test suite is not evidence that the product works. This section is the
procedure and the evidence for using the **app** the way a user does: the real
Next.js app on `:3000` against the real FastAPI app on `:8000`, driven through
a real browser, with every network response inspected.

### Boot the two apps against a throwaway database

```powershell
# Terminal 1 — API on a local SQLite file
$env:JWT_SECRET="local-enterprise-jwt-secret-32-chars-min!"
$env:ENCRYPTION_KEY="local-enterprise-encryption-key-32b="
$env:DATABASE__URL="sqlite+aiosqlite:///./enterprise.db"
$env:DATABASE_MIGRATION__URL="sqlite+aiosqlite:///./enterprise.db"
$env:LLM_API_KEY="mock-key"
$env:OTEL_SDK_DISABLED="true"
uv run --project apps/api python -m uvicorn api.main:app --host 0.0.0.0 --port 8000

# Terminal 2 — web
pnpm dev:web
```

`apps/web/.env.local` must point at the API:

```dotenv
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
INTERNAL_API_URL=http://127.0.0.1:8000
```

> **Never point a local run at a remote database.** The checked-in
> `apps/api/.env` names a remote Supabase URL and a remote Upstash Redis; the
> env vars above must be exported so they win (`load_dotenv(…, override=False)`),
> and `ALLOW_REMOTE_DDL` must stay unset.

SQLite is a first-class local target as of Gate A: the runtime registers the
`set_config` / `cosine_distance` / `app_tenant_for_workspace` function shims
(`api/sqlite_compat.py`) and the lifespan creates the 14 tables that exist only
in the Alembic chain (`api/sqlite_schema.py`). Before those two fixes the local
app could not sign anyone up and answered **500** on half the authenticated
surface.

### The journeys that were executed (2026-12-06)

| Journey | What happened |
| ------- | ------------- |
| Landing page | Renders. The only failed request is a non-functional analytics beacon (`ERR_NAME_NOT_RESOLVED`) |
| Signup | **201**; a personal tenant + personal workspace are provisioned; the dashboard loads with **zero 4xx/5xx** |
| Workspace Settings | Loads; the Consent Scopes panel renders the **real** consent record |
| Login round-trip | `POST /auth/login` → **200**; **23** API calls on the dashboard, **0** failures |
| Sign out | The account menu item is **"Log out"** (not "Sign out"); `POST /auth/logout` → **204**; the session marker is cleared |
| A1/A2 invitation | The emailed link renders for an **anonymous** visitor; "Create account to join" carries the token into signup; the signup shows "You have been invited"; the invitee lands in the **owner's** workspace; **24** API calls, **0** failures |

### The A1/A2 invitation flow, end to end

```powershell
# 1. The owner creates an invitation (202; the raw token is NOT in the response).
Invoke-RestMethod -Method Post `
  "http://127.0.0.1:8000/api/v1/workspaces/$workspaceId/invitations" `
  -Headers @{ Authorization = "Bearer $ownerToken" } `
  -ContentType 'application/json' `
  -Body '{"email":"invitee@example.test","role":"member"}'
# => {"status":"recorded","delivery":"pending","invitation_id":"…","email":"…","role":"member","expires_at":"…"}
```

The delivery channel is email. The link is
`{FRONTEND_URL}/invite-workspace/{raw_token}` — a **workspace** invitation has
its own public page, separate from the organization invitation page at
`/invite/{token}`. The page offers two paths:

* **not signed in** → "Create account to join" → `/signup?invitation_token=…`.
  Presenting a valid token at signup *is* the acceptance: the account is
  provisioned in the **inviting** tenant and gets **no** personal tenant.
* **signed in** → "Accept Invitation" → `POST
  /api/v1/workspaces/invitations/{token}/accept`.

The local email provider is a mock: outside production it logs the **full**
message body, which is where the raw token can be recovered. In production only
a short preview is logged, so a live token never reaches a log.

### Negative controls (all run against the live local app)

| Control | Answer |
| ------- | ------ |
| Reuse a consumed invitation token | **400 `invitation_invalid`** |
| A stranger in another tenant reads the owner's workspace | **404** (no cross-tenant existence oracle) |
| A stranger accepts the invitation | **400 `invitation_invalid`** |
| The owner's invitation list after a second member joined | **200** (it answered **500** before the Gate A fix) |

### What the walkthrough is *not*

It ran against **SQLite**, which has no row-level security. The RLS guarantees
are evidenced by the live PostgreSQL suites and by `pnpm verify:pg`, not by this
walkthrough — a browser walkthrough against PostgreSQL is carried into Train B.

---

## 6. What this profile does not prove

Be explicit about the boundary:

- **No generic OIDC.** Keycloak here is a SAML IdP. Google/Microsoft OIDC
  providers are separate implementations.
- **No invitation management UI.** The invitation **API** is complete and
  exercised, and a public page accepts an invitation, but there is no screen to
  create or list invitations and no in-app inbox for invitations whose email
  failed. A resend action and an invitation dashboard belong to Train C.
- **Per-tenant IdP configuration and key rotation.** One IdP is configured at a
  time (environment or `sso_providers.saml`); multi-tenant IdP management is
  Train C2. Replay protection for this single IdP is implemented (one-time
  request cache + `InResponseTo` + `Destination`) and was proved live.
- **The tenant lookup is PostgreSQL-dependent.** Under SQLite there is no RLS,
  so the scoped-lookup defect described above is invisible to a SQLite run.
- **No browser cookie delivery on the SAML callback.** The callback returns
  tokens in the body; the cookie-only delivery path used by password login is
  not wired there yet.
- **No production key management.** JWTs are HS256 with `JWT_SECRET`; there is
  no HSM/KMS asymmetric issuance.
- **SQLite by default.** RLS and the migration chain are PostgreSQL-only. Use
  `pnpm verify:pg` for the database guarantees.
- **The enterprise routers are real, but many are thin.** Enabling them proves
  mounting and auth behavior, not that every enterprise workflow is complete.

For the current module status and gates, see
[`docs/plans/2026-12-05-modules-01-02-enterprise-auth-tenancy.md`](../plans/2026-12-05-modules-01-02-enterprise-auth-tenancy.md).
