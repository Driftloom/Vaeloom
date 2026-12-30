import asyncio
import contextlib
import logging
import threading
import time

import jwt

_jwks_clients: dict[str, object] = {}
_jwks_force_refresh_after: dict[str, float] = {}
_jwks_refresh_lock = threading.Lock()
_JWKS_FORCED_REFRESH_COOLDOWN_SECONDS = 30.0
_auth_logger = logging.getLogger(__name__)


def _get_jwks_client(jwks_url: str):
    client = _jwks_clients.get(jwks_url)
    if client is None:
        from jwt import PyJWKClient

        client = PyJWKClient(jwks_url, cache_jwk_set=True, lifespan=3600)
        _jwks_clients[jwks_url] = client
    return client


def _get_signing_key_with_bounded_refresh(jwks_client, jwks_url: str, token: str):
    """Look up signing key, allowing at most one forced refresh per cooldown.

    PyJWT 2.15+ suppresses automatic refetch on unknown ``kid`` for 30s after
    any successful JWKS fetch, which can reject a freshly rotated key if the
    Auth API fallback is unavailable. Allow one bounded refresh per cooldown
    window so genuine rotations succeed promptly without turning unknown
    ``kid`` values into an unbounded JWKS amplifier.
    """
    try:
        return jwks_client.get_signing_key_from_jwt(token)
    except jwt.PyJWKClientError as exc:
        if "Unable to find a signing key" not in str(exc):
            raise
        now = time.monotonic()
        with _jwks_refresh_lock:
            if now < _jwks_force_refresh_after.get(jwks_url, 0.0):
                raise
            _jwks_force_refresh_after[jwks_url] = (
                now + _JWKS_FORCED_REFRESH_COOLDOWN_SECONDS
            )
        jwks_client.get_signing_keys(refresh=True)
        return jwks_client.get_signing_key_from_jwt(token)
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from ..config import settings
from ..database import async_session_factory as _default_session_factory
from ..services.auth_service import auth_service
from .exception_handler import denial as _denial

# /metrics stays public: Prometheus scrapes without credentials, and route
# counters carry no PII. Edge protections (IP allowlist, WAF) still apply.
#
# Interactive docs and the OpenAPI schema are deliberately NOT listed. An
# unauthenticated /openapi.json hands a stranger the entire API surface — every
# route, every parameter, every response schema — which is reconnaissance for
# everything else, and nothing in the build depends on them being open
# (scripts/gen_openapi.py calls app.openapi() in-process). They remain reachable
# to a caller presenting a valid token.
PUBLIC_PATHS = frozenset({
    "/",
    "/health",
    "/health/ready",
    "/health/startup",
    "/metrics",
    "/csrf-token",
    "/api/v1/auth/signup",
    "/api/v1/auth/login",
    "/api/v1/auth/refresh",
    "/api/v1/auth/mfa/verify",
    "/api/v1/auth/verify-email",
    "/api/v1/auth/resend-verification",
    "/api/v1/auth/forgot-password",
    "/api/v1/auth/reset-password",
    "/api/v1/auth/saml/callback",
    "/api/v1/auth/saml/metadata",
    "/api/v1/auth/saml/login",
    "/api/v1/gmail/webhook",
    "/api/v1/consent/scopes",
    "/api/v1/connectors/composio/apps",
})
PUBLIC_PREFIXES = frozenset({
    "/api/v1/auth/sso/",
    "/scim",
})

# A public prefix can still contain endpoints that are not part of the public
# protocol it serves. SCIM clients authenticate with a SCIM bearer token, but
# the endpoint that *issues* those tokens is a tenant-admin operation and must
# see the normal product auth. Exact paths only: adding a suffix here must not
# open a prefix.
PUBLIC_PREFIX_EXCEPTIONS = frozenset({
    "/scim/tokens",
})

# External webhook senders (GitHub/Stripe-style) authenticate with per-connector
# HMAC signatures, not user JWTs. The inbound-webhook route performs full HMAC
# verification itself, so the middleware lets signature-bearing requests through
# and still 401s unsigned anonymous calls. Unsigned calls WITH a user JWT keep
# working as operator-initiated deliveries.
_WEBHOOK_HMAC_HEADERS = ("x-hub-signature-256", "x-webhook-signature")


def _carries_webhook_signature(request: Request) -> bool:
    return any(request.headers.get(header) for header in _WEBHOOK_HMAC_HEADERS)


def extract_api_key_credential(request: Request) -> str | None:
    """Return the API key presented on the request, or ``None``.

    One definition, used by the auth path and by both rate limiters, so the
    rules cannot drift: a key is only an API key when it is presented in the
    ``X-API-Key`` slot (never in ``Authorization``, where a Bearer value
    belongs) or as a ``Bearer vael_…`` value, and only when it has the
    ``vael_`` prefix and is long enough to be a real key.

    The shape gate is not cosmetic: it keeps a malformed header off the
    database lookup path entirely.
    """
    headers = getattr(request, "headers", None)
    if headers is None:
        return None

    api_key_raw = headers.get("X-API-Key")
    auth_header = headers.get("Authorization", "")
    if not isinstance(auth_header, str):
        auth_header = ""

    if not isinstance(api_key_raw, str) or not api_key_raw.strip():
        api_key_raw = None
    if isinstance(api_key_raw, str) and api_key_raw.startswith("Bearer "):
        # Wrong slot: Authorization values (incl. test mocks returning one
        # string for every header) must not enter the API-key DB lookup.
        api_key_raw = None
    if isinstance(api_key_raw, str) and (
        not api_key_raw.startswith("vael_") or len(api_key_raw) < 20
    ):
        # Shape gate: real keys are vael_<32B64> (len >= 40). Anything else
        # cannot match a stored prefix — skip the DB round-trip entirely.
        api_key_raw = None
    if not api_key_raw and auth_header.startswith("Bearer vael_"):
        api_key_raw = auth_header.removeprefix("Bearer ").strip()
    return api_key_raw


class AuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, session_factory=None):
        super().__init__(app)
        # Injectable for tests (mirrors IdempotencyMiddleware/TenantMiddleware):
        # production default is the global engine factory.
        self._session_factory = session_factory or _default_session_factory

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if path in PUBLIC_PATHS:
            return await call_next(request)
        for prefix in PUBLIC_PREFIXES:
            if path.startswith(prefix) and path not in PUBLIC_PREFIX_EXCEPTIONS:
                return await call_next(request)

        if (
            path.startswith("/api/v1/connectors/")
            and path.endswith("/inbound-webhook")
            and _carries_webhook_signature(request)
        ):
            return await call_next(request)

        # Pass OPTIONS preflight through so CORSMiddleware can handle it
        if request.method == "OPTIONS":
            return await call_next(request)

        # Check for X-API-Key header or Bearer vael_ key. isinstance guards:
        # header values must be str — anything else (mocks, ASGI edge cases)
        # falls through to the standard Bearer path instead of hitting the DB.
        api_key_raw = extract_api_key_credential(request)
        auth_header = request.headers.get("Authorization", "")
        if not isinstance(auth_header, str):
            auth_header = ""

        if api_key_raw:
            from datetime import UTC, datetime

            from sqlalchemy import select

            from ..models.schema import ApiKey
            from ..services.api_keys import api_key_manager

            async with self._session_factory() as db:
                prefix = api_key_raw[:10]
                result = await db.execute(
                    select(ApiKey).where(ApiKey.key_prefix == prefix, ApiKey.enabled)
                )
                keys = result.scalars().all()
                matched_key = None
                for k in keys:
                    if k.expires_at and k.expires_at.replace(tzinfo=UTC) < datetime.now(UTC):
                        continue
                    if api_key_manager.validate_key(api_key_raw, k.key_hash):
                        matched_key = k
                        break

                if not matched_key:
                    return _denial(401, "Invalid or expired API key", request)

                matched_key.last_used = datetime.now(UTC)
                await db.commit()

                user_id = str(matched_key.user_id)
                tenant_id = str(matched_key.tenant_id) if matched_key.tenant_id else None
                request.state.user = {
                    "sub": user_id,
                    "user_id": user_id,
                    "tenant_id": tenant_id,
                    "permissions": matched_key.permissions or [],
                    "api_key_id": str(matched_key.id),
                }
                request.state.user_id = user_id
                request.state.tenant_id = tenant_id
                # The key is now a validated identity. The rate limiter uses
                # this marker to give the key its own budget instead of the
                # user's: an API key is a separate caller, not the member who
                # created it.
                request.state.api_key_id = str(matched_key.id)
                request.state.auth_via = "api_key"
                return await call_next(request)

        # HttpOnly session cookie (GAP-AUTH-01). The browser client cannot read
        # this cookie, so the Authorization header is absent for every web
        # request; the cookie *is* the credential. A missing or malformed cookie
        # must fail closed exactly like a missing header rather than falling
        # through to "authenticated as nobody".
        if not auth_header.startswith("Bearer "):
            from ..services.session_cookies import read_access_cookie

            cookie_token = read_access_cookie(request)
            if not cookie_token:
                return _denial(401, "Not authenticated", request)
            auth_header = f"Bearer {cookie_token}"
            request.state.auth_via = "cookie"

        token = auth_header.removeprefix("Bearer ")
        try:
            payload = None
            try:
                payload = jwt.decode(
                    token,
                    settings.jwt_secret,
                    algorithms=[settings.jwt_algorithm],
                    options={"require": ["exp", "sub"]},
                )
            except jwt.ExpiredSignatureError:
                raise
            except Exception:
                supa_secret = getattr(settings, "supabase_jwt_secret", "")
                supa_url = getattr(settings, "supabase_url", "")
                verified = False

                # 1. Try HMAC secret if configured
                if supa_secret:
                    try:
                        payload = jwt.decode(
                            token,
                            supa_secret,
                            algorithms=["HS256"],
                            options={"verify_aud": False, "require": ["exp", "sub"]},
                        )
                        verified = True
                    except jwt.ExpiredSignatureError:
                        raise
                    except Exception:
                        pass

                # 2. Try Supabase JWKS (for ES256/RS256 asymmetric keys)
                if not verified and supa_url:
                    try:
                        jwks_url = f"{supa_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
                        jwks_client = _get_jwks_client(jwks_url)
                        signing_key = await asyncio.to_thread(
                            _get_signing_key_with_bounded_refresh,
                            jwks_client,
                            jwks_url,
                            token,
                        )
                        payload = jwt.decode(
                            token,
                            signing_key.key,
                            algorithms=["ES256", "RS256"],
                            options={"verify_aud": False, "require": ["exp", "sub"]},
                        )
                        verified = True
                    except jwt.ExpiredSignatureError:
                        raise
                    except Exception:
                        pass

                # 3. Try Supabase Auth API verification fallback
                if not verified and supa_url:
                    try:
                        import time

                        import httpx
                        supa_key = getattr(settings, "supabase_anon_key", "")
                        headers = {"Authorization": f"Bearer {token}"}
                        if supa_key:
                            headers["apikey"] = supa_key
                        async with httpx.AsyncClient(timeout=2.0) as client:
                            resp = await client.get(
                                f"{supa_url.rstrip('/')}/auth/v1/user", headers=headers
                            )
                            if resp.status_code == 200:
                                user_data = resp.json()
                                now_ts = int(time.time())
                                payload = {
                                    "sub": user_data.get("id"),
                                    "email": user_data.get("email"),
                                    "user_metadata": user_data.get("user_metadata", {}) or {},
                                    "iat": now_ts,
                                    "exp": now_ts + 3600,
                                }
                                verified = True
                    except Exception:
                        pass

                if not verified:
                    raise jwt.InvalidTokenError("Token verification failed: untrusted or invalid signature")

            jti = payload.get("jti")
            user_id = payload.get("sub") or payload.get("user_id")
            email = payload.get("email")

            # Check if this user exists in the database
            # If a user exists with matching email (e.g. Supabase OAuth for existing user),
            # synchronize the user_id so all RLS and workspaces match seamlessly.
            db_user_id = user_id
            try:
                from sqlalchemy import func, select, text

                from ..models.schema import User as _User
                async with self._session_factory() as _s:
                    u = None
                    tenant_id = payload.get("tenant_id")
                    if user_id:
                        import uuid as _uuid
                        try:
                            await _s.execute(
                                text("SELECT set_config('app.user_id', :uid, true)"),
                                {"uid": str(user_id)},
                            )
                            res = await _s.execute(select(_User.id, _User.tenant_id).where(_User.id == _uuid.UUID(str(user_id))))
                            row = res.first()
                            if row:
                                u, tenant_id = row[0], row[1]
                        except Exception:
                            pass
                    if not u and email:
                        # ZERO-TRUST: Prevent Account Takeover via Unverified Email.
                        # Only link to an existing account by email if the token explicitly asserts email_verified is True.
                        user_meta = payload.get("user_metadata") or {}
                        app_meta = payload.get("app_metadata") or {}
                        is_verified = (
                            payload.get("email_verified") is True
                            or user_meta.get("email_verified") is True
                            or app_meta.get("email_verified") is True
                            or bool(payload.get("email_confirmed_at"))
                            or bool(user_meta.get("email_confirmed_at"))
                        )
                        if is_verified:
                            with contextlib.suppress(Exception):
                                await _s.execute(
                                    text("SELECT set_config('app.lookup_email', :email, true)"),
                                    {"email": str(email).strip().lower()},
                                )
                            res = await _s.execute(
                                select(_User.id, _User.tenant_id).where(
                                    func.lower(_User.email) == str(email).strip().lower()
                                )
                            )
                            row = res.first()
                            if row:
                                u, tenant_id = row[0], row[1]
                    if u:
                        db_user_id = str(u)
                        if tenant_id:
                            payload["tenant_id"] = str(tenant_id)
            except Exception as _lookup_exc:
                _auth_logger.warning("AuthMiddleware user lookup failed: %s", _lookup_exc)

            user_id = db_user_id
            payload["sub"] = str(user_id)

            iat = payload.get("iat")
            iat_val = float(iat) if isinstance(iat, (int, float)) else None

            # Only verify revocation if jti is present (native tokens)
            if jti:
                try:
                    async with self._session_factory() as _rev_session:
                        revoked, _reason = await auth_service.is_token_revoked_async(
                            jti=jti,
                            user_id=str(user_id) if user_id else None,
                            iat=iat_val,
                            raw_token=token,
                            db=_rev_session,
                        )
                except Exception as e:
                    import logging as _log

                    _log.getLogger(__name__).warning(
                        "revocation check unavailable, failing closed: %s", e
                    )
                    return _denial(401, "Authorization unavailable — try again", request)
                if revoked:
                    return _denial(401, "Token has been revoked", request)

            request.state.user = payload
            request.state.user_id = user_id
            request.state.tenant_id = payload.get("tenant_id")
            request.state.workspace_id = payload.get("workspace_id")
        except jwt.ExpiredSignatureError:
            return _denial(401, "Token expired", request)
        except jwt.InvalidTokenError:
            return _denial(401, "Invalid token", request)

        return await call_next(request)
