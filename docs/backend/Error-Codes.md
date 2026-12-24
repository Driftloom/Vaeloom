# Error Codes

> **Status:** the single registry for the product error envelope (A0.2, §36.8).
> Runtime source of truth: `apps/api/src/api/errors.py` (`ERROR_REGISTRY`).
> Adding a code is a two-file change: registry + this table. A code that is not
> listed here is not part of the contract.

## Envelope

Every 4xx/5xx response (except SCIM) is `application/problem+json`:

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

Rules:

1. `error.code` is a stable snake_case string. HTTP status lives in `status`.
2. `error.request_id` is always present and equals the `X-Request-ID` header.
3. `error.docs_url` is always present.
4. `error.message` is human-readable and safe to display.
5. `error.details` is typed per code and never contains secrets.
6. `detail` is the legacy top-level duplicate, retained for one release.
7. Validation errors put field errors in `error.details.fields`.
8. SCIM uses RFC 7644 (`application/scim+json`) and does not use this envelope.

## Generic status codes

| Code | Status | Meaning |
|---|---|---|
| `bad_request` | 400 | Malformed request the server will not process |
| `unauthorized` | 401 | Missing or invalid credential |
| `forbidden` | 403 | Authenticated but not permitted |
| `not_found` | 404 | Resource does not exist or is not visible (a resource in another tenant is reported as not found, never as forbidden) |
| `method_not_allowed` | 405 | Route exists, method does not |
| `conflict` | 409 | State conflict (duplicate, concurrent change) |
| `gone` | 410 | Resource existed and is permanently gone |
| `payload_too_large` | 413 | Body exceeds the configured limit |
| `unsupported_media_type` | 415 | Content-Type is not accepted |
| `validation_error` | 422 | Field validation failed; see `details.fields` |
| `locked` | 423 | Temporarily locked; see `Retry-After` and `details.locked_until` |
| `rate_limited` | 429 | Quota exhausted; see `Retry-After` |
| `internal_error` | 500 | Unhandled server defect |
| `bad_gateway` | 502 | Upstream returned an invalid response |
| `service_unavailable` | 503 | Dependency down or unavailable; retry later |
| `gateway_timeout` | 504 | Upstream timed out |

## Product codes

| Code | Status | Meaning | `details` |
|---|---|---|---|
| `invalid_credentials` | 401 | Email/password (or equivalent) rejected | — |
| `mfa_required` | 401 | Password accepted; MFA challenge required | `{challenge_token}` |
| `email_verification_required` | 403 | Sensitive action requires a verified email | `{resend_available}` |
| `step_up_required` | 403 | Recent re-authentication required | `{action, methods}` |
| `upgrade_required` | 403 | Tenant plan does not include the feature | `{feature}` |
| `tenant_suspended` | 403 | Tenant is not ACTIVE | `{tenant_id}` |
| `tenant_not_found` | 404 | Tenant does not exist | — |
| `tenant_mismatch` | 403 | Caller tried to act on another tenant | `{requested_tenant_id}` |
| `session_limit_reached` | 409 | Concurrent-session cap reached | `{limit, sessions:[{id,ip,user_agent,last_activity}]}` |
| `invitation_invalid` | 400 | Invitation token unknown, expired, revoked or reused | — |
| `invitation_not_found` | 404 | No workspace invitation exists for this token | — |
| `invitation_email_mismatch` | 403 | Invitation was issued to a different email address | — |
| `invitation_tenant_mismatch` | 403 | The accepting account belongs to a different tenant than the invitation (workspace **or** organization invitation) | — |
| `invitation_already_pending` | 409 | A pending invitation already exists for that address | `{invitation_id, expires_at}` |
| `already_member` | 409 | Target account is already a member of the workspace | `{user_id}` |
| `invalid_role` | 400 | Role is unknown or cannot be assigned by invitation | — |
| `saml_replay_detected` | 401 | SAML assertion/request ID was already consumed | — |
| `saml_request_invalid` | 400 | SAML request id is unknown, expired or malformed; `Destination`/`RelayState` rejected | — |
| `sso_not_provisioned` | 503 | No tenant is bound to the SAML IdP configuration | — |
| `sso_domain_not_verified` | 403 | The address domain is not listed as verified on the tenant | `{domain}` |
| `identity_belongs_to_another_tenant` | 403 | The address already exists in a different tenant; no linking is performed | — |
| `scim_token_forbidden` | 403 | Caller may not mint a SCIM token for that tenant | `{tenant_id}` |

## SCIM (RFC 7644)

```json
{
  "schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"],
  "detail": "User already exists",
  "status": "409",
  "scimType": "uniqueness"
}
```
