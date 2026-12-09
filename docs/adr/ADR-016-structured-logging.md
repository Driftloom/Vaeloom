# ADR-016: Structured Logging with structlog

| Metadata | Value |
|----------|-------|
| **Status** | Accepted |
| **Date** | 2026-07-22 |
| **Deciders** | Engineering Team |

## Context

Vaeloom requires structured, machine-parseable logs for production debugging, audit trails, and observability integration. Logs must include correlation IDs, tenant context, agent execution traces, and be filterable by severity without regex parsing of unstructured text.

Options considered: structlog, standard logging with JSON formatter, Loguru, python-json-logger.

## Decision

Use **structlog** for structured logging with a JSON formatter in production and pretty-printing in development.

Configuration:
- `structlog.processors` chain: `add_log_level` → `TimeStamper` → `add_correlation_id` → `JSONRenderer`
- Correlation ID injected via `CorrelationIDMiddleware` using `structlog.thread_local.clear()` per request
- Formatters: `JSONRenderer` in production, `ConsoleRenderer` in development (auto-detected from `service_environment`)
- Logger initialized once in `setup_logging()` at application startup
- `get_logger(__name__)` pattern used throughout — bound loggers with module context

## Consequences

**Positive:**
- JSON logs integrate directly with OpenTelemetry, CloudWatch, Datadog, and Grafana Loki without log shippers
- Correlation IDs in every log entry enable end-to-end request tracing across services
- Structured key-value pairs (`event="agent_execution"`, `agent_id="...", `duration_ms=1234`) are queryable
- Development pretty-printing with colors and timestamps improves DX
- Thread-local context ensures multi-tenant isolation in logging

**Negative:**
- structlog requires explicit processor configuration — misconfiguration can silently drop log fields
- Thread-local context must be explicitly cleared between requests (handled by middleware, but easy to forget)
- Some third-party libraries use standard logging — must configure `structlog.stdlib.LoggerFactory` for compatibility
- JSON log output is less human-readable without a log shipper or terminal formatter

## Amendment (2026-12-07): one canonical logging module, no circular import

**Context.** Two modules defined the same middleware classes:
`apps/api/src/api/infrastructure/logging.py` and a byte-for-byte twin at
`apps/api/src/api/infrastructure/log.py`. `main.py` wired the first; the
logging test suite imported the second. So the tests exercised middleware the
application never ran.

The duplication also hid a live defect. `apps/api/src/api/logging.py` — a
legacy re-export path — imported from `api.infrastructure.logging`, which
imported the request-scoped context vars and `_redact` back from
`api.logging`. The two modules were circularly dependent, and the shim wrapped
its import in `except Exception: pass`, which swallowed the resulting
`ImportError`. The outcome then depended on import order:
`from api.logging import StructuredJsonFormatter` worked or failed depending on
which module happened to be imported first. `apps/api/tests/test_logging.py`
failed to collect with
`ImportError: cannot import name 'StructuredJsonFormatter' from 'api.logging'`.

**Decision.**

- `apps/api/src/api/infrastructure/logging.py` is the **canonical** module. It
  owns the formatters, the middleware, the request-scoped context vars
  (`correlation_id_var`, `tenant_id_var`, `user_id_var`) and `_redact`.
- `apps/api/src/api/logging.py` is a **one-way re-export** of the canonical
  module, kept only so existing `from api.logging import ...` call sites keep
  working. The import must not be wrapped in a bare `except`: a swallowed
  import failure turns a loud error into a missing attribute discovered much
  later.
- The canonical module must never import back from `api.logging`.
- `apps/api/src/api/infrastructure/log.py` — the duplicate twin — is
  **deleted**. A re-declaration of either middleware class under any other
  filename is the same defect.
- Secret detection has one source of truth:
  `api/temporal/validation.py:SECRET_KEYS` (31 keys, measured 2026-12-07).
  Redaction, workflow-history validation and graph-state validation all read
  it; none may fork a copy.

**Consequences.**

- `apps/api/tests/test_logging_wiring.py` fails if the twin returns, if any
  source file imports it, if either middleware class is declared more than
  once, or if importing the canonical module before the legacy path breaks the
  legacy path (checked in a fresh interpreter, so the result does not depend on
  pytest's collection order).
- Note that the implementation uses **stdlib `logging`** with a custom
  `StructuredJsonFormatter`, not structlog as the Decision section above
  describes. The behavioural requirements above — correlation id, tenant
  context, redaction, JSON in production and pretty in development — are met;
  the processor-chain wording does not describe the code as it stands.

## Amendment (2026-12-07): one service credential path for Trigger tasks

**Context.** The Trigger.dev tasks in `apps/web/src/trigger/` each hand-rolled
their own `fetch`. One carried an API key; `connector-sync` and `agent-run`
carried none, so both made unauthenticated calls that came back 401 — and
because each only checked `response.ok` and then returned a hardcoded status,
both reported success while doing nothing. `connector-sync` also put
`workspace_id` in a JSON body, which the route ignores: the route reads the
workspace from `request.state.workspace_id`, populated by `TenantMiddleware`
from the `X-Workspace-ID` header.

**Decision.**

- `apps/web/src/trigger/service-call.ts` is the **only** place that resolves
  the service credential, attaches `X-API-Key`, encodes path segments and
  parses FastAPI error bodies. Every task goes through `callBackend`.
- The credential is `VAELOOM_SERVICE_API_KEY` (`BACKEND_API_KEY` is an alias),
  shaped `vael_` + at least 20 characters — the same gate the backend auth
  middleware applies. A task with no usable credential refuses to make the
  request rather than calling unauthenticated.
- A route that reads the workspace from request state receives
  `X-Workspace-ID`; a route that takes the workspace as a query parameter, or
  verifies it itself, does not.
- `apps/web/src/trigger/__tests__/trigger-credential-guard.test.ts` enforces
  this structurally, so a new task that bypasses the helper fails the suite
  rather than shipping an unauthenticated call.
