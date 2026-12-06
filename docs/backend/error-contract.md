# Error Contract (RFC 7807 superset)

> **Status:** A0.2 COMPLETE 2026-12-05 — one envelope for every handler,
> middleware denial, 422, and 500. `error.code` is a stable **string** from
> [`apps/api/src/api/errors.py`](../../apps/api/src/api/errors.py), documented in
> [Error-Codes.md](./Error-Codes.md). `request_id` equals the `X-Request-ID`
> header; `docs_url` is always present. Legacy `detail` keys are preserved.
> SCIM is the one exception and uses RFC 7644 (`application/scim+json`).
> **Sibling:** [pagination-standard.md](./pagination-standard.md).

## 1. Runtime shape

`middleware/exception_handler.py` builds every product error through
`problem_envelope()`. This covers:

- `unified_exception_handler` (all `StarletteHTTPException` / `ApiError`)
- `generic_exception_handler` (unhandled 500s)
- `validation_exception_handler` (422; field errors in `error.details.fields`)
- `denial()` (all middleware short-circuits: auth, CSRF, tenant, IP filter,
  rate limit, body size)
- `llm_provider_exception_handler` (503) and the Temporal 503

```json
// HTTP 403 — every error body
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

`type` uses the hyphenated code slug; `docs_url` uses the registry key. Both
are derived from the same `ErrorSpec`, so they cannot drift.

### 1a. Codes are strings, not status numbers

Before A0.2, `error.code` was the integer HTTP status (e.g. `404`). It is now a
stable snake_case string (e.g. `not_found`). The HTTP status remains in
`status`. The web client already types `code` as `string`
(`apps/web/src/lib/api.ts`).

### 1b. SCIM is RFC 7644, not this envelope

`services/scim.py` raises `ScimError`, handled by `scim_exception_handler` and
served as `application/scim+json`:

```json
{
  "schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"],
  "detail": "User 'x@example.com' already exists",
  "status": "409",
  "scimType": "uniqueness"
}
```

## 2. Rules

1. `error.code` is a registered string; an endpoint may not invent one ad hoc.
2. `error.request_id` is always present and equals `X-Request-ID`.
3. `error.docs_url` is always present.
4. `error.message` is human-readable and safe to display.
5. `error.details` is typed per code and never contains secrets.
6. `detail` is the legacy top-level duplicate, retained for one release.
7. Validation errors put field errors in `error.details.fields`.
8. SCIM does not use this envelope.

## 3. Adding a code

Two files, one change: add the `ErrorSpec` to `ERROR_REGISTRY` and the row to
[Error-Codes.md](./Error-Codes.md). `tests/test_error_envelope.py` pins the
envelope shape and the registry naming rules.


## 4. Unversioned infra paths — why they bypass `/api/v1`

These paths are intentionally NOT under `/api/v1` (code refs are
`apps/api/src/api/main.py`):

| Path                                              | Defined                                            | Why unversioned                                                                                                                                                                                                                                     |
| ------------------------------------------------- | -------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /health`, `/health/ready`, `/health/startup` | `main.py:425` (`health.router`, prefix `/health`)  | Liveness/readiness probes from load balancers and k8s must succeed without auth and must NOT break on an API major-version bump — versioning a probe endpoint risks taking healthy hosts out of rotation during migration.                          |
| `GET /csrf-token`                                 | `main.py:384`                                      | Bootstraps CSRF protection itself: the SPA fetches the double-submit token before any authenticated `/api/v1` call. Versioning/auth-gating it would be circular (auth middleware lists it in `PUBLIC_PATHS`; CSRF middleware skips `/api/v1/auth`). |
| `GET /metrics`                                    | `main.py:406` (Prometheus `Instrumentator.expose`) | Scraped by Prometheus, not by API clients; Prometheus scrape configs target a fixed path. A `/v1` → `/v2` rename would silently stop metrics collection.                                                                                            |
| `/docs`, `/openapi.json`, `/redoc`                | FastAPI defaults                                   | Developer tooling, not product API surface; excluded from versioning by FastAPI convention.                                                                                                                                                         |

Rule of thumb: **`/api/v1` versions the product API consumed by clients; infra
endpoints are consumed by the platform (probes, scrapers, browsers, docs
tooling) and stay version-independent.** If an infra endpoint ever gains
versioned semantics, it moves under `/api/v1` as a new endpoint — the
unversioned path is never repurposed.

Rate-limiting note (zero-trust parity): only `/health`, `/health/ready`,
`/docs`, `/openapi.json`, `/redoc` skip rate limiting
(`middleware/rate_limit.py:15`). `/csrf-token`, `/metrics`, and
`/health/startup` ARE rate-limited — the spec's per-operation `429`s reflect
exactly that.

## Related Documents

- [pagination-standard.md](./pagination-standard.md) — pagination standard +
  outliers
- [API-Versioning.md](./API-Versioning.md) — lifecycle + Sunset convention
- [Rate-Limiting.md](./Rate-Limiting.md) — limiter behavior (note §1b drift)
- [Authentication.md](./Authentication.md) — Bearer JWT flow
