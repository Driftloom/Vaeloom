# ADR-049: Sentry error tracking is conditional, fail-open, and PII-scrubbed

- **Status:** Accepted
- **Date:** 2026-12-19
- **Supersedes:** nothing
- **Affects:** `apps/api/src/api/infrastructure/sentry.py`, `apps/api/src/api/config.py`, `apps/api/src/api/main.py`, `apps/web/src/lib/error-tracking.ts`, `apps/web/src/lib/error-tracking-boundary.tsx`, `apps/web/src/instrumentation.ts`, `apps/web/src/middleware.ts`, `apps/web/next.config.js`, `apps/web/Dockerfile`, `docker-compose.prod.yml`, `apps/api/tests/test_sentry_and_demo_fixes.py`, `apps/web/src/lib/__tests__/error-tracking.test.ts`

## Context

Error tracking is optional for Vaeloom. Local demos and test suites must run with
no outbound telemetry, and a telemetry configuration error must never block API
startup or a web build.

The previous integration violated both rules:

1. `setup_sentry()` checked only that `SENTRY_DSN` was non-empty, then called
   `sentry_sdk.init()` without a guard at `api.main` import time. A placeholder
   DSN raised `BadDsn` and stopped the API and every test that imported it.
2. `apps/web/next.config.js` imported `withSentryConfig` from the
   `@sentry/nextjs` root. v11 exports it from `@sentry/nextjs/config`, so a
   configured DSN broke `next build` with `withSentryConfig is not a function`.
3. Request headers, cookies, tokens, and user traits could reach Sentry, and
   expected 4xx denials and provider outages created noise that hid real bugs.
4. The browser CSP did not admit the Sentry ingest origin, so client reports
   failed silently when a DSN was configured.

## Decision

1. **Opt-in.** Sentry starts only when a DSN is configured. An empty
   `SENTRY_DSN` (API) or `NEXT_PUBLIC_SENTRY_DSN` / `SENTRY_DSN` (web) leaves
   the SDK off with zero network traffic and zero console noise.
2. **Fail-open.** API setup catches every exception, logs the exception class
   name only (never the DSN), and returns `False`. `capture_exception_if_enabled`
   also never raises. Web setup does nothing without a DSN.
3. **Privacy by default.** Sentry `data_collection` turns off user info, cookies,
   HTTP bodies, URL query parameters, GenAI inputs and outputs, database query
   data, and stack-frame local variables (`stack_frame_variables: False`).
   `before_send` scrubs sensitive keys (authorization, cookies, tokens,
   passwords, API keys, secrets) and URL-like values recursively through
   mappings and lists in request headers/data/env, tags, extra/contexts, and
   breadcrumbs; removes email, username, IP address, and name from the user
   context; strips query strings and fragments and redacts secret path segments
   (such as `/invitations/<token>/accept`) from `request.url` and URL-like
   values; drops `request.query_string`; and sanitizes breadcrumb messages,
   URLs, and nested `data` (including `href` and list entries). List-valued
   `request.data`/`request.env` are traversed like mappings; containers nested
   beyond the 4-level depth budget are replaced with `[Filtered]` rather than
   passed through. The request `path` tag carries only a matched route
   template; unmatched paths are
   omitted. The web tracker sends only an opaque user id and applies its own
   event sanitization (sensitive-key scrubbing, query/fragment stripping on
   request URLs, tag values, breadcrumb messages/URLs, and direct URL-like
   breadcrumb `data` values).
4. **Denial filtering.** Expected client errors (HTTP 4xx) and provider
   availability failures (`LLMProviderError`, `TemporalUnavailableError`) are
   dropped before transmission on the API. The web tracker ignores
   `AbortError`.
5. **Tracing off by default.** `SENTRY_TRACES_SAMPLE_RATE` defaults to `0.0` and
   is clamped to `0.0`-`1.0`; the production template sets `0.0` (error-only),
   and an operator must raise it deliberately when API tracing is wanted. The
   web tracker hard-codes `tracesSampleRate: 0`.
6. **CSP stays narrow.** The web middleware derives the Sentry ingest origin
   from the configured DSN and adds only that origin to `connect-src`; a
   malformed DSN adds nothing. The Next.js config loads `withSentryConfig` from
   `@sentry/nextjs/config`.
7. **Build-time web configuration.** Next.js inlines `NEXT_PUBLIC_SENTRY_DSN`
   during `next build`, so `apps/web/Dockerfile` declares
   `ARG NEXT_PUBLIC_SENTRY_DSN` and exports it before the build, and
   `docker-compose.prod.yml` forwards it. In `instrumentation.ts`, `SENTRY_DSN`
   is the server-side DSN when set; a trimmed non-blank `SENTRY_DSN` takes
   precedence and `NEXT_PUBLIC_SENTRY_DSN` is the fallback. Browser and API
   reporting are verified separately.

## Consequences

- Local runs and tests produce no Sentry traffic; the API starts even with a
  malformed or placeholder DSN.
- Misconfigured telemetry fails silently in production except for one warning
  log line; operations must monitor startup logs and the Sentry project's event
  volume to confirm reporting works.
- Default error payloads carry fewer debugging details (no cookies, request
  bodies, or user PII). Investigators rely on opaque ids and scrubbed context,
  and must add tags deliberately.
- Tracing stays disabled until an operator raises
  `SENTRY_TRACES_SAMPLE_RATE` (API) or changes the hard-coded web rate.
- The web crash boundary only tells the user a report was sent when
  `captureError()` confirms transmission; without a destination it shows a
  retry message instead.
- Changing `NEXT_PUBLIC_SENTRY_DSN` in production requires rebuilding the web
  image with the new build argument; changing runtime environment variables
  alone does not update the DSN inlined into the browser bundle.
- Regression coverage lives in `apps/api/tests/test_sentry_and_demo_fixes.py`
  and `apps/web/src/lib/__tests__/error-tracking.test.ts`.
