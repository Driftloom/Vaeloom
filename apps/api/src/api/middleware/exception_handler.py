import contextlib
import logging
import uuid

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..config import settings
from ..errors import ERROR_REGISTRY, default_code_for_status, docs_url_for, get_error_spec
from ..infrastructure.sentry import capture_exception_if_enabled
from ..utils.path_redaction import safe_request_path

logger = logging.getLogger(__name__)

#: Base URI for stable machine-readable error types (RFC 7807 `type`).
ERROR_TYPE_BASE = "https://api.vaeloom.app/errors"

#: Media type for all error responses (Loop 4 cutover). The web client parses
#: bodies with res.json() regardless of content-type (verified in api.ts),
#: and legacy detail keys are preserved — so this is wire-compatible.
PROBLEM_MEDIA_TYPE = "application/problem+json"


def request_id_for(request: Request | None) -> str:
    """The request id that is also sent as ``X-Request-ID``.

    CorrelationIDMiddleware sets ``request.state.correlation_id`` before the
    CSRF/Auth middleware run and mirrors it to ``X-Request-ID`` on the response.
    Handlers use the same value; when a request bypassed the middleware (unit
    tests, direct handler calls) a fresh UUID keeps the contract non-null.
    """
    if request is not None:
        with contextlib.suppress(Exception):
            rid = getattr(request.state, "correlation_id", None)
            if rid:
                return str(rid)
    return str(uuid.uuid4())


def problem_envelope(
    status_code: int,
    message: object,
    details: object = None,
    request: Request | None = None,
    code: str | None = None,
) -> dict:
    """The one product error envelope (A0.2 / §36.8).

    ``error.code`` is a stable snake_case string from ``api.errors``;
    ``request_id`` and ``docs_url`` are always present. ``success`` and
    ``error.message``/``error.details`` remain for existing clients, and the
    handlers keep adding the legacy top-level ``detail``.
    """
    resolved_code = code or default_code_for_status(status_code)
    spec = get_error_spec(resolved_code)
    title = spec.title if resolved_code in ERROR_REGISTRY else "Error"
    body: dict = {
        "success": False,
        "error": {
            "code": resolved_code,
            "message": message,
            "details": details,
            "request_id": request_id_for(request),
            "docs_url": docs_url_for(resolved_code),
        },
        "type": f"{ERROR_TYPE_BASE}/{resolved_code.replace('_', '-')}",
        "title": title,
        "status": status_code,
    }
    if request is not None:
        with contextlib.suppress(Exception):
            body["instance"] = str(request.url.path)
    return body


def _exc_code_and_details(exc: StarletteHTTPException) -> tuple[str | None, object]:
    """Extract an explicit code/details from an exception, if it carries them.

    Two supported forms:
    - ``ApiError``: attributes ``code`` / ``details``.
    - ``HTTPException(detail={"code": ..., "message": ..., "details": ...})``:
      services that must not import the dependency layer can still name a code.
    """
    code = getattr(exc, "code", None)
    details = getattr(exc, "details", None)
    detail = exc.detail
    if isinstance(detail, dict) and "code" in detail:
        code = detail.get("code") or code
        details = detail.get("details", details)
    return code, details


def _exc_message(exc: StarletteHTTPException) -> object:
    if isinstance(exc.detail, dict) and "code" in exc.detail:
        return exc.detail.get("message") or exc.detail.get("detail") or get_error_spec(
            str(exc.detail.get("code"))
        ).title
    return exc.detail


async def unified_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    # Preserve the legacy top-level ``detail`` key. ``denial()`` and
    # ``validation_exception_handler()`` both do this, and the web client parses
    # ``detail``; omitting it here made every HTTPException 4xx/5xx report
    # ``detail: undefined`` even though the envelope carried ``error.message``.
    code, details = _exc_code_and_details(exc)
    message = _exc_message(exc)
    body = problem_envelope(exc.status_code, message, details, request, code=code)
    return JSONResponse(
        status_code=exc.status_code,
        content={**body, "detail": message},
        media_type=PROBLEM_MEDIA_TYPE,
        headers={"X-Request-ID": body["error"]["request_id"]},
    )


async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422s in the same envelope.

    FastAPI's default ``{"detail": [...]}`` shape is preserved verbatim under
    ``detail`` for backward compatibility. Field errors additionally land in
    ``error.details.fields`` (§36.8 rule 9).

    Pydantic v2 error dicts carry ``ctx.error`` (an exception instance) which
    is not JSON-serializable — stringify the context so the handler itself
    can never 500 on a 422.
    """
    import json as _json

    raw_errors = exc.errors()
    try:
        fields = _json.loads(_json.dumps(raw_errors, default=str))
    except Exception:
        fields = [{"msg": str(e)} for e in raw_errors]
    body = problem_envelope(422, "Validation failed", {"fields": fields}, request)
    return JSONResponse(
        status_code=422,
        content={**body, "detail": fields},
        media_type=PROBLEM_MEDIA_TYPE,
        headers={"X-Request-ID": body["error"]["request_id"]},
    )


def denial(
    status_code: int,
    detail: str,
    request: Request | None = None,
    headers: dict | None = None,
    code: str | None = None,
    details: object = None,
) -> JSONResponse:
    """Middleware denial with the same envelope (Loop 3 + A0.2).

    Middleware short-circuits before exception handlers, so denials here build
    the envelope directly. Legacy ``detail`` key is preserved verbatim —
    clients parsing ``detail`` keep working. Pass-through ``headers`` keeps
    Retry-After / X-IP-Allowlist behavior intact.
    """
    body = problem_envelope(status_code, detail, details, request, code=code)
    response_headers = dict(headers or {})
    response_headers.setdefault("X-Request-ID", body["error"]["request_id"])
    return JSONResponse(
        status_code=status_code,
        content={**body, "detail": detail},
        headers=response_headers,
        media_type=PROBLEM_MEDIA_TYPE,
    )


async def llm_provider_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """503 for upstream LLM / embedding provider failures.

    A missing key, a refused connection, an upstream 5xx, and an empty
    embedding vector are one class of event from the caller's side: this
    service cannot serve the request right now. That is 503 (retry later),
    not 500 (we are broken). Returning 500 sent these to the client's
    error budget as server defects and told callers the request was
    unrecoverable, when retrying after a provider recovery is exactly
    what succeeds.

    Registered per-class against ``LLMProviderError`` in ``main.py`` rather
    than caught at each LLM call site: the ~30 raise sites in
    ``services/llm_service.py`` all mean the same thing, and a
    try/except per site would rot the first time someone adds one. The
    registration is also why this cannot swallow real bugs — only
    ``LLMProviderError`` (and ``LLMTransientError``, which subclasses it)
    ever reaches this function; everything else still falls through to
    ``generic_exception_handler`` as a 500.

    Mirrors the Temporal-unavailable 503 precedent, which is also a
    dependency-is-down rather than a bug-is-here.
    """
    logger.warning(
        "LLM provider unavailable  path=%s  method=%s  error=%s",
        safe_request_path(request),
        request.method,
        exc,
    )
    detail = "LLM provider unavailable"
    body = problem_envelope(
        503, detail, str(exc)[:500], request, code="service_unavailable"
    )
    return JSONResponse(
        status_code=503,
        content={**body, "detail": detail},
        media_type=PROBLEM_MEDIA_TYPE,
        headers={"X-Request-ID": body["error"]["request_id"]},
    )


def _scrub_unmatched_path_tag(request: Request) -> str | None:
    """Return the matched route template, never the concrete request path.

    Parameterised routes (for example ``/invitations/{token}/accept``) carry
    secrets in the raw path. Starlette exposes the matched route object on
    ``request.scope['route']``; its ``path`` is the template. If no route
    matched (404) omit the tag rather than shipping the raw path.
    """
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    return template if isinstance(template, str) and template else None


async def generic_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", None) or str(uuid.uuid4())
    logger.exception("Unhandled exception  correlation_id=%s  path=%s  method=%s", correlation_id, safe_request_path(request), request.method)
    tags: dict[str, str] = {"correlation_id": correlation_id}
    route_path = _scrub_unmatched_path_tag(request)
    if route_path:
        tags["path"] = route_path
    capture_exception_if_enabled(exc, **tags)
    error = problem_envelope(500, "Internal server error", None, request, code="internal_error")
    # Only leak the correlation_id in non-production (debug) mode (FIND-SEC-015).
    if getattr(settings, "debug", False):
        error["error"]["correlation_id"] = correlation_id
    return JSONResponse(
        status_code=500,
        content={**error, "detail": "Internal server error"},
        media_type=PROBLEM_MEDIA_TYPE,
        headers={"X-Request-ID": error["error"]["request_id"]},
    )
