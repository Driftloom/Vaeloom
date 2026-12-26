"""Conditional, privacy-preserving Sentry integration for the FastAPI API.

Sentry initializes only when ``SENTRY_DSN`` is explicitly configured, so local
demo runs and automated test suites produce zero outbound network traffic or
console noise. When active, Sentry data collection is restricted: user info,
cookies, request bodies, query params, and GenAI data are off, and request
headers/cookies/auth tokens plus expected HTTP client denials (4xx/429) and
provider unavailability errors are scrubbed or dropped before transmission.
"""

from __future__ import annotations

import logging
from typing import Any

from ..config import settings
from ..utils.path_redaction import sanitize_url

logger = logging.getLogger(__name__)

_SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "x-csrf-token",
        "x-api-key",
        "x-service-auth",
        "x-forwarded-authorization",
        "password",
        "passwd",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "secret",
        "api_key",
        "encryption_key",
        "jwt",
        "jwt_secret",
        "client_secret",
        "private_key",
    }
)
_PII_USER_FIELDS: frozenset[str] = frozenset({"email", "username", "ip_address", "name"})
_FILTERED = "[Filtered]"


_BREADCRUMB_URL_KEYS: frozenset[str] = frozenset({"url", "uri", "href", "path", "from", "to"})


def _is_url_like(key: str, value: str) -> bool:
    return (
        key.lower() in _BREADCRUMB_URL_KEYS
        or value.startswith("/")
        or value.lower().startswith(("http://", "https://"))
    )


def _scrub_value(value: Any, *, max_depth: int, key_hint: str = "") -> Any:
    if max_depth <= 0:
        # Never return an unscrubbed container once the depth budget expires:
        # sensitive keys or URL secrets nested deeper would leak verbatim.
        if isinstance(value, (dict, list, tuple)):
            return _FILTERED
        if isinstance(value, str) and _is_url_like(key_hint, value):
            return sanitize_url(value)
        return value
    if isinstance(value, dict):
        return _scrub_mapping(value, max_depth=max_depth - 1, key_hint=key_hint)
    if isinstance(value, (list, tuple)):
        return [
            _scrub_value(item, max_depth=max_depth - 1, key_hint=key_hint)
            for item in value
        ]
    if isinstance(value, str) and _is_url_like(key_hint, value):
        return sanitize_url(value)
    return value


def _scrub_mapping(mapping: Any, *, max_depth: int = 4, key_hint: str = "") -> Any:
    """Redact sensitive keys and URL secrets recursively through dicts/lists."""
    if max_depth <= 0:
        if isinstance(mapping, (dict, list, tuple)):
            return _FILTERED
        if isinstance(mapping, str) and _is_url_like(key_hint, mapping):
            return sanitize_url(mapping)
        return mapping
    if isinstance(mapping, (list, tuple)):
        return [
            _scrub_value(item, max_depth=max_depth - 1, key_hint=key_hint)
            for item in mapping
        ]
    if not isinstance(mapping, dict):
        return mapping
    scrubbed: dict[Any, Any] = {}
    for key, value in mapping.items():
        key_str = str(key)
        key_lower = key_str.lower()
        if key_lower in _SENSITIVE_KEYS or any(
            marker in key_lower for marker in ("secret", "password", "token", "api_key")
        ):
            scrubbed[key] = _FILTERED
        elif isinstance(value, (dict, list, tuple)):
            scrubbed[key] = _scrub_value(value, max_depth=max_depth, key_hint=key_str)
        elif isinstance(value, str) and _is_url_like(key_str, value):
            scrubbed[key] = sanitize_url(value)
        else:
            scrubbed[key] = value
    return scrubbed


def _scrub_breadcrumb_data(data: Any) -> Any:
    return _scrub_mapping(data)


def _scrub_breadcrumbs(breadcrumbs: Any) -> Any:
    """Redact sensitive breadcrumb data and strip URL secrets from messages."""
    if not isinstance(breadcrumbs, dict):
        return breadcrumbs
    values = breadcrumbs.get("values")
    if isinstance(values, list):
        cleaned: list[Any] = []
        for crumb in values:
            if not isinstance(crumb, dict):
                cleaned.append(crumb)
                continue
            scrubbed = _scrub_mapping(crumb)
            for field in ("message", "url"):
                if isinstance(scrubbed.get(field), str):
                    scrubbed[field] = sanitize_url(scrubbed[field])
            if isinstance(scrubbed, dict) and "data" in scrubbed:
                scrubbed["data"] = _scrub_breadcrumb_data(scrubbed["data"])
            cleaned.append(scrubbed)
        breadcrumbs["values"] = cleaned
    return breadcrumbs


def _is_ignored_exception(exc: BaseException | None) -> bool:
    """Return True for expected 4xx HTTP errors, validation errors, or upstream 503s."""
    if exc is None:
        return False
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from ..services.llm_service import LLMProviderError
    from ..temporal.client import TemporalUnavailableError

    if isinstance(exc, StarletteHTTPException) and getattr(exc, "status_code", 500) < 500:
        return True
    return isinstance(exc, (RequestValidationError, LLMProviderError, TemporalUnavailableError))


def before_send(event: dict[str, Any], hint: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Scrub request secrets/PII and drop expected client/provider exceptions."""
    exc_info = (hint or {}).get("exc_info")
    if isinstance(exc_info, tuple) and len(exc_info) >= 2 and isinstance(exc_info[1], BaseException):
        if _is_ignored_exception(exc_info[1]):
            return None

    request_ctx = event.get("request")
    if isinstance(request_ctx, dict):
        if isinstance(request_ctx.get("headers"), dict):
            request_ctx["headers"] = _scrub_mapping(request_ctx["headers"])
        if "cookies" in request_ctx:
            request_ctx["cookies"] = _FILTERED
        if "data" in request_ctx:
            request_ctx["data"] = _scrub_value(request_ctx["data"], max_depth=4)
        if "env" in request_ctx:
            request_ctx["env"] = _scrub_value(request_ctx["env"], max_depth=4)
        if isinstance(request_ctx.get("url"), str):
            request_ctx["url"] = sanitize_url(request_ctx["url"])
        if "query_string" in request_ctx:
            request_ctx["query_string"] = _FILTERED

    user_ctx = event.get("user")
    if isinstance(user_ctx, dict):
        for field in _PII_USER_FIELDS:
            user_ctx.pop(field, None)

    tags = event.get("tags")
    if isinstance(tags, dict):
        event["tags"] = _scrub_mapping(tags)

    event["breadcrumbs"] = _scrub_breadcrumbs(event.get("breadcrumbs"))

    for section in ("extra", "contexts"):
        if isinstance(event.get(section), dict):
            event[section] = _scrub_mapping(event[section])

    return event


def setup_sentry() -> bool:
    """Initialize Sentry SDK if ``settings.sentry_dsn`` is non-empty."""
    dsn = (getattr(settings, "sentry_dsn", "") or "").strip()
    if not dsn:
        logger.debug("Sentry disabled (SENTRY_DSN not set)")
        return False

    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.logging import LoggingIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration
    except ImportError as exc:
        logger.warning("SENTRY_DSN set but sentry-sdk unavailable: %s", exc)
        return False

    rate = float(getattr(settings, "sentry_traces_sample_rate", 0.0) or 0.0)
    clamped_rate = max(0.0, min(1.0, rate))

    try:
        sentry_sdk.init(
            dsn=dsn,
            environment=settings.service_environment,
            release=f"{settings.service_name}@{settings.service_version}",
            data_collection={
                "user_info": False,
                "cookies": {"mode": "off"},
                "http_bodies": [],
                "url_query_params": {"mode": "off"},
                "gen_ai": {"inputs": False, "outputs": False},
                "database_query_data": False,
                "stack_frame_variables": False,
            },
            traces_sample_rate=clamped_rate,
            before_send=before_send,
            integrations=[
                StarletteIntegration(),
                FastApiIntegration(),
                LoggingIntegration(level=None, breadcrumb_level=logging.INFO, event_level=None),
            ],
        )
    except Exception as exc:  # noqa: BLE001 - telemetry must never break app startup
        # A malformed/placeholder DSN (e.g. the repo's `.env.example` value) makes
        # sentry_sdk raise BadDsn from init(). setup_sentry() runs at api.main
        # import time, so letting that propagate took down the whole API and every
        # test that imports it. Telemetry is optional: log the failure class only
        # (never the DSN) and continue without Sentry.
        logger.warning("Sentry disabled: invalid configuration (%s)", type(exc).__name__)
        return False
    logger.info(
        "Sentry initialized (env=%s, release=%s@%s, traces_sample_rate=%.2f)",
        settings.service_environment,
        settings.service_name,
        settings.service_version,
        clamped_rate,
    )
    return True


def is_sentry_enabled() -> bool:
    """Return True when Sentry DSN is configured and an active client exists."""
    if not (getattr(settings, "sentry_dsn", "") or "").strip():
        return False
    try:
        import sentry_sdk

        client = sentry_sdk.get_client()
        return bool(client and client.is_active())
    except Exception:
        return False


def capture_exception_if_enabled(exc: BaseException, **tags: str | None) -> str | None:
    """Capture an unexpected exception in Sentry only when active; never raises."""
    if not is_sentry_enabled() or _is_ignored_exception(exc):
        return None
    try:
        import sentry_sdk

        with sentry_sdk.new_scope() as scope:
            for k, v in tags.items():
                if v:
                    scope.set_tag(k, str(v)[:128])
            return sentry_sdk.capture_exception(exc)
    except Exception:
        return None
