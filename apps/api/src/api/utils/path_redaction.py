"""Privacy helpers for request paths and URL-bearing event fields.

Invitation, verification, and reset flows place single-use bearer secrets in
URL path segments (for example ``/invitations/<token>/accept``). Logs and
Sentry events must never carry those concrete segments. When Starlette has
matched a route we prefer its template; otherwise we redact known secret
bearer segments and opaque token-shaped segments before anything is logged.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

REDACTED = "[Filtered]"

# Path segments whose following segment is an opaque bearer secret.
_SECRET_PARENT_SEGMENTS: frozenset[str] = frozenset(
    {
        "invitations",
        "invitation",
        "invites",
        "invite",
        "invite-workspace",
        "reset",
        "reset-password",
        "password-reset",
        "verification",
        "verify-email",
        "token",
        "tokens",
        "secret",
        "secrets",
        "signing-key",
        "signing-keys",
    }
)

# Template placeholders (`{token}`, `[token]`) are safe route descriptions.
_TEMPLATE_SEGMENT_RE = re.compile(r"^(?:\{[^{}]+\}|\[[^\]]+\])$")
# JWTs (three long base64url parts) are secrets wherever they appear in a path.
# The part-length floor keeps dotted hostnames such as `api.vaeloom.app` intact.
_JWT_SEGMENT_RE = re.compile(
    r"^[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}$"
)
_OPAQUE_TOKEN_RE = re.compile(r"^(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9_-]{32,}$")


def _is_secret_bearing(segment: str) -> bool:
    if not segment or _TEMPLATE_SEGMENT_RE.match(segment):
        return False
    return bool(_JWT_SEGMENT_RE.match(segment) or _OPAQUE_TOKEN_RE.match(segment))


def redact_secret_path_segments(path: str) -> str:
    """Replace secret path segments with ``[Filtered]`` while preserving shape."""
    if not isinstance(path, str) or "/" not in path:
        return path
    segments = path.split("/")
    cleaned: list[str] = []
    redact_next = False
    changed = False
    for segment in segments:
        if redact_next:
            redact_next = False
            if segment and not _TEMPLATE_SEGMENT_RE.match(segment):
                cleaned.append(REDACTED)
                changed = True
                continue
        if not segment:
            cleaned.append(segment)
            continue
        if _is_secret_bearing(segment):
            cleaned.append(REDACTED)
            changed = True
            continue
        if segment.lower() in _SECRET_PARENT_SEGMENTS:
            redact_next = True
        cleaned.append(segment)
    return "/".join(cleaned) if changed else path


def _strip_query_and_fragment(value: str) -> str:
    if "?" not in value and "#" not in value:
        return value
    try:
        parts = urlsplit(value)
    except ValueError:
        return value
    if not parts.query and not parts.fragment:
        return value
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def sanitize_url(value: Any) -> Any:
    """Drop query/fragment and redact secret path segments in a URL-like string."""
    if not isinstance(value, str):
        return value
    stripped = _strip_query_and_fragment(value)
    try:
        parts = urlsplit(stripped)
    except ValueError:
        return stripped
    redacted_path = redact_secret_path_segments(parts.path)
    if redacted_path == parts.path:
        return stripped
    return urlunsplit((parts.scheme, parts.netloc, redacted_path, parts.query, parts.fragment))


def matched_route_template(request: Any) -> str | None:
    """Return the matched Starlette route template, if routing populated one."""
    scope = getattr(request, "scope", None)
    if not isinstance(scope, dict):
        return None
    route = scope.get("route")
    template = getattr(route, "path", None)
    return template if isinstance(template, str) and template else None


def safe_request_path(request: Any) -> str:
    """Return a log-safe path: matched route template, else redacted path."""
    template = matched_route_template(request)
    if template:
        return template
    try:
        raw = request.url.path
    except Exception:
        return ""
    if not isinstance(raw, str):
        return ""
    return redact_secret_path_segments(raw)
