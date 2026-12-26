import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
import time

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from ..config import settings

logger = logging.getLogger(__name__)

# ── Redis fallback for multi-worker (F-06 / EXC-P13-07) ──────────────────
# In-memory dict is single-process only (uvicorn --workers 1). When REDIS_URL
# is set (PaaS / multi-worker), tokens are stored in Redis with TTL 3600 so
# any worker can validate. Falls back to in-memory for local/test.
_redis_client = None
_redis_retry_after = 0.0
_REDIS_RETRY_COOLDOWN = 30.0


def _get_redis():
    global _redis_client, _redis_retry_after
    if _redis_client is not None:
        return _redis_client
    if time.monotonic() < _redis_retry_after:
        return None
    _redis_retry_after = time.monotonic() + _REDIS_RETRY_COOLDOWN
    redis_url = os.environ.get("REDIS_URL") or getattr(settings, "redis__url", "") or getattr(settings, "rate_limit_redis_url", "")
    if not redis_url or redis_url == "redis://localhost:6379/0":
        # Don't use default localhost in test/dev without explicit REDIS_URL — keep in-memory
        # Only use Redis when explicitly configured via REDIS_URL env for multi-worker
        if not os.environ.get("REDIS_URL"):
            return None
    try:
        import redis  # type: ignore

        client = redis.Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=1, socket_timeout=1)
        client.ping()
        _redis_client = client
        logger.info("CSRF store using Redis at %s", redis_url.split("@")[-1])
        return _redis_client
    except Exception as e:
        env = getattr(settings, "service_environment", "local")
        if env in ("production", "staging"):
            logger.warning("CRITICAL: CSRF Redis unavailable in %s, multi-pod CSRF at risk; falling back to in-memory: %s", env, e)
        else:
            logger.debug("CSRF Redis unavailable, using in-memory: %s", e)
        return None

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# Zero-trust: CSRF skip is explicit per-path only. The old blanket
# SKIP_PREFIXES={"/api/v1/auth"} skipped every current AND future auth endpoint.
# Bearer-header APIs are CSRF-immune by design; cookie-authenticated mutating
# calls still require the double-submit token. /csrf-token itself must stay
# skipped (it issues the token).
#
# /api/v1/auth/saml/callback is skipped for a different reason: it is a
# cross-site form POST made by the identity provider, which cannot carry a
# double-submit token. Its protection is the one-time request id and the
# signed assertion: the response must echo a request id this SP issued, and
# that id is consumed on first use. A CSRF token would add nothing there and
# would make the SAML HTTP-POST binding impossible.
#
# /api/v1/auth/refresh used to be skipped unconditionally. That was correct when
# refresh only accepted a body token. Now the browser client presents its refresh
# credential as an ambient HttpOnly cookie, which makes the endpoint
# CSRF-reachable: an attacker page could force a rotation, and because rotation
# invalidates the previous token, repeatedly forcing it locks the victim out.
# It is no longer skipped here; the cookie rule below decides, so bearer-based
# SDK refreshes stay exempt while cookie-based browser refreshes are challenged.
SKIP_PATHS = frozenset({"/health", "/health/ready", "/docs", "/openapi.json", "/redoc", "/metrics", "/csrf-token", "/api/v1/gmail/webhook", "/api/v1/auth/signup", "/api/v1/auth/login", "/api/v1/auth/forgot-password", "/api/v1/auth/reset-password", "/api/v1/auth/saml/callback"})
SKIP_PREFIXES = frozenset({"/scim"})
# The token-minting endpoint lives under /scim but is a cookie-reachable
# management operation. It is excluded so a cookie-authenticated POST must
# present the double-submit token; a Bearer caller is still exempt through
# ``has_explicit_header_credential`` below.
SKIP_PREFIX_EXCEPTIONS = frozenset({"/scim/tokens"})

# /api/v1/auth/refresh used to be skipped outright. That was safe only while the
# refresh credential arrived exclusively in the request body, because a body
# field is one the browser will not populate on a cross-site request. The cookie
# migration changes that: the browser now presents its refresh credential as an
# ambient HttpOnly cookie, which an attacker page can cause the browser to send.
# Rotation makes this materially worse than a plain read — it invalidates the
# previous token, so forcing it repeatedly locks the victim out.
#
# Rather than re-adding a blanket skip, the exemption below is conditional on the
# credential actually being explicit. An SDK or CLI caller sending a body token is
# exempt exactly as before; a browser caller arriving on the cookie is challenged.
REFRESH_PATH = "/api/v1/auth/refresh"

#: POST /api/v1/auth/sso/{provider} exchanges an explicit provider token from
#: the request body for a Vaeloom session. The credential is not ambient — a
#: cross-site page cannot forge it — so the double-submit token protects
#: nothing there. The endpoint is public (the caller has no Vaeloom credential
#: yet), so without this exemption the SDK flow is broken by a check that does
#: not apply to it.
#:
#: The pattern is deliberately narrow: exactly one path segment after the
#: prefix, POST only. A blanket "/api/v1/auth/sso" prefix skip is the exact
#: anti-pattern this file removed for /api/v1/auth.
SSO_TOKEN_PATH_PATTERN = re.compile(r"^/api/v1/auth/sso/[^/]+$")


def has_explicit_header_credential(request: Request) -> bool:
    """True only for credentials a browser cannot attach cross-site.

    ``Authorization: Bearer …`` and ``X-API-Key`` are set by the caller's own
    code. Any other ``Authorization`` scheme (notably ``Basic``) is *not*
    explicit for this purpose: the auth middleware falls back to the ambient
    session cookie for a non-Bearer header, so treating it as explicit would
    let a cross-site request bypass the double-submit check.
    """
    authorization = request.headers.get("Authorization", "")
    if authorization.startswith("Bearer "):
        return True
    return bool(request.headers.get("X-API-Key"))


def _csrf_signing_key(secret: str) -> bytes:
    return hmac.new(secret.encode(), b"vaeloom-csrf-v1", hashlib.sha256).digest()


def _sign_token(token: str, secret: str) -> str:
    return hmac.new(_csrf_signing_key(secret), token.encode(), hashlib.sha256).hexdigest()


def _verify_token(token: str, signature: str, secret: str) -> bool:
    expected = _sign_token(token, secret)
    return hmac.compare_digest(expected, signature)


class CSRFTokenStore:
    def __init__(self):
        self._tokens: dict[str, float] = {}
        self._ttl: float = 3600.0

    def generate(self) -> str:
        token = secrets.token_urlsafe(32)
        # Try Redis first (multi-worker)
        redis_client = _get_redis()
        if redis_client is not None:
            try:
                redis_client.set(f"csrf:{token}", "1", ex=int(self._ttl))
                return token
            except Exception as e:
                logger.debug("CSRF Redis setex failed, fallback to memory: %s", e)
        self._tokens[token] = time.monotonic() + self._ttl
        self._evict()
        return token

    def validate(self, token: str) -> bool:
        redis_client = _get_redis()
        if redis_client is not None:
            try:
                if redis_client.exists(f"csrf:{token}"):
                    return True
                # Fallback check memory in case token was generated before Redis was available
            except Exception as e:
                logger.debug("CSRF Redis exists failed: %s", e)
        self._evict()
        return token in self._tokens

    def _evict(self) -> None:
        now = time.monotonic()
        expired = [k for k, expiry in self._tokens.items() if now >= expiry]
        for k in expired:
            del self._tokens[k]


_token_store = CSRFTokenStore()


class CSRFMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path

        if path in SKIP_PATHS or any(path.startswith(p) and path not in SKIP_PREFIX_EXCEPTIONS for p in SKIP_PREFIXES) or (path.startswith("/api/v1/connectors/") and path.endswith("/inbound-webhook")):
            return await call_next(request)

        if request.method in MUTATING_METHODS:
            # An explicit header credential is not attachable by a cross-site
            # page, so those callers are CSRF-immune. The predicate is exact:
            # `Authorization: Basic …` is NOT explicit here, because auth falls
            # back to the session cookie for any non-Bearer scheme.
            from .exception_handler import denial as _denial

            if has_explicit_header_credential(request):
                return await call_next(request)

            # The posture for every endpoint is unchanged: a mutating request
            # must present the double-submit token, whatever it authenticates
            # with. The single exception is /auth/refresh, and only when the
            # caller used the explicit body token rather than the ambient
            # session cookie. Narrowing the exemption this way keeps the SDK
            # working without re-opening a cross-site rotation path.
            from ..services.session_cookies import reads_session_cookie

            if path == REFRESH_PATH and not reads_session_cookie(request):
                return await call_next(request)

            # The SSO token exchange carries an explicit provider token in the
            # body: not ambient, so not forgeable cross-site.
            if (
                request.method == "POST"
                and SSO_TOKEN_PATH_PATTERN.match(path)
            ):
                return await call_next(request)

            csrf_header = request.headers.get("X-CSRF-Token", "")
            csrf_cookie = request.cookies.get("csrf_token", "")

            if not csrf_header or not csrf_cookie:
                return _denial(403, "CSRF token missing — GET /csrf-token then send X-CSRF-Token header + csrf_token cookie", request)

            cookie_parts = csrf_cookie.split(":", 1)
            if len(cookie_parts) != 2:
                return _denial(403, "Invalid CSRF token", request)

            cookie_token, cookie_sig = cookie_parts

            if not _verify_token(cookie_token, cookie_sig, settings.jwt_secret):
                return _denial(403, "Invalid CSRF token", request)

            if not await asyncio.to_thread(_token_store.validate, cookie_token):
                return _denial(403, "CSRF token expired", request)

            if not hmac.compare_digest(csrf_header.encode(), cookie_token.encode()):
                return _denial(403, "CSRF token mismatch", request)

        return await call_next(request)


def create_csrf_token() -> tuple[str, str]:
    token = _token_store.generate()
    sig = _sign_token(token, settings.jwt_secret)
    cookie_value = f"{token}:{sig}"
    return token, cookie_value
