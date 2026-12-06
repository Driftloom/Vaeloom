"""Tenant-scoped rate limiting (A6).

The platform limiter (``middleware/rate_limit.py``) is an outer IP flood
guard: it runs before Auth, so it cannot know who the caller is and keys
every bucket by client address. This middleware is the *budget* layer. It
runs after Auth and Tenant, so the identity it reads is validated, and it
enforces:

* ``rl:{tenant_id}:user:{user_id}`` — one member's budget;
* ``rl:{tenant_id}:api_key:{hash}`` — one API key's aggregate budget;
* ``rl:{tenant_id}:ip:{addr}`` — the fallback for a tenant-scoped request
  with no resolved identity;
* ``rl:{tenant_id}:tenant`` — the tenant's aggregate ceiling.

The per-caller bucket is what keeps one member from exhausting the tenant's
capacity; the aggregate bucket is what keeps a hundred members from
collectively exceeding the plan's ceiling.

Identity is taken from the request state that Auth populated, never from a
raw header: an API key is only an identity after it has been validated, and
a caller who rotates an unvalidated header must not be able to mint fresh
buckets. The API-key digest is a one-way hash, so the raw key never reaches
a bucket name or a metric label.

Failure policy: a dead rate-limit store **fails open**. The limiter is a
blast-radius control, not an isolation boundary — auth, RLS, and the outer
flood guard still apply. The outage is logged once and counted in
``rate_limit_degraded_total`` so the degraded state is visible rather than
silent. This is an availability choice, and it is documented as such: it is
not an isolation guarantee.
"""

from __future__ import annotations

import hashlib
import logging
import time

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from ..services.tenant_rate_limits import TenantRateQuota, resolve_quota
from .rate_limit import SKIP_PATHS, APIKeyRateLimiter, MemoryBackend, RedisBackend

logger = logging.getLogger("vaeloom-api.middleware.tenant_rate_limit")

#: Header names. The platform limiter uses the same names, so the tenant
#: values win when both apply (see ``rate_limit._add_rate_limit_headers``).
HEADER_LIMIT = "X-RateLimit-Limit"
HEADER_REMAINING = "X-RateLimit-Remaining"
HEADER_RESET = "X-RateLimit-Reset"
HEADER_BY = "X-RateLimit-By"


class TenantRateLimitMiddleware(BaseHTTPMiddleware):
    """Per-tenant and per-caller request budgets."""

    def __init__(
        self,
        app,
        redis_url: str | None = None,
        window_seconds: int = 60,
        api_key_limit: int = 500,
        backend=None,
        enabled: bool = True,
    ):
        super().__init__(app)
        self.window_seconds = window_seconds
        self.enabled = enabled
        self.api_key_limit = api_key_limit
        self.backend = backend or (RedisBackend(redis_url) if redis_url else MemoryBackend())
        self._backend_degraded_logged = False

    # -- helpers ---------------------------------------------------------

    def _backend_degraded(self, exc: Exception) -> None:
        if not self._backend_degraded_logged:
            logger.warning(
                "Tenant rate-limit store unavailable, failing OPEN: %s", exc
            )
            self._backend_degraded_logged = True
        try:
            from ..infrastructure.metrics import inc_rate_limit_degraded

            inc_rate_limit_degraded()
        except Exception:
            pass

    @staticmethod
    def _api_key_digest(request: Request) -> str | None:
        """Digest of the API key that Auth already validated.

        ``request.state.api_key_id`` is set by the auth middleware only after
        the key matched a stored hash, so its presence is proof that the key
        is real. The raw key is preferred for the digest (it identifies the
        key exactly); the id is the fallback when the raw value is gone.
        """
        api_key_id = getattr(request.state, "api_key_id", None)
        if not api_key_id:
            return None
        raw = request.headers.get("X-API-Key") or ""
        if not raw:
            authorization = request.headers.get("Authorization", "")
            if isinstance(authorization, str) and authorization.startswith("Bearer vael_"):
                raw = authorization.removeprefix("Bearer ").strip()
        if raw:
            return APIKeyRateLimiter.digest(raw)
        return str(api_key_id)

    @staticmethod
    def _scope_for(request: Request) -> tuple[str | None, str]:
        """Return ``(scope_key, scope_kind)`` for the caller.

        Precedence: API key → user → IP. The API key is the caller's own
        identity when it authenticated with one, so it gets its own bucket;
        otherwise the user is the identity.
        """
        api_key_id = getattr(request.state, "api_key_id", None)
        if api_key_id:
            digest = TenantRateLimitMiddleware._api_key_digest(request)
            if digest:
                return f"api_key:{digest}", "api_key"

        user_id = getattr(request.state, "user_id", None)
        if user_id:
            return f"user:{user_id}", "user"

        host = request.client.host if request.client else "unknown"
        return f"ip:{host}", "ip"

    def _quota_for(self, request: Request) -> TenantRateQuota:
        return resolve_quota(
            getattr(request.state, "tenant_plan", None),
            getattr(request.state, "tenant_settings", None),
            window_seconds=self.window_seconds,
        )

    async def _remaining(self, key: str, limit: int) -> int:
        try:
            return await self.backend.get_remaining(key, limit, self.window_seconds)
        except Exception:
            return limit

    # -- dispatch --------------------------------------------------------

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not self.enabled:
            return await call_next(request)
        if request.url.path in SKIP_PATHS or request.method == "OPTIONS":
            return await call_next(request)

        tenant_id = getattr(request.state, "tenant_id", None)
        scope_key, scope_kind = self._scope_for(request)

        if scope_kind == "api_key":
            # An API key is a caller identity in its own right, so it gets a
            # budget even when the key is not bound to a tenant. The bucket
            # namespace follows the tenant when there is one.
            prefix = f"rl:{tenant_id}:api_key" if tenant_id else "rl:apikey"
            limiter = APIKeyRateLimiter(
                self.backend, self.api_key_limit, self.window_seconds, key_prefix=prefix
            )
            bucket = f"{prefix}:{scope_key.removeprefix('api_key:')}"
            limit = self.api_key_limit
        else:
            if not tenant_id:
                # No tenant context: the outer flood limiter owns this request.
                return await call_next(request)
            quota = self._quota_for(request)
            bucket = f"rl:{tenant_id}:{scope_key}"
            limit = quota.scope_limit

        tenant_bucket = f"rl:{tenant_id}:tenant" if tenant_id else None
        tenant_limit = None
        if tenant_bucket is not None:
            tenant_limit = self._quota_for(request).per_tenant

        try:
            # Aggregate first: when the tenant is already at its ceiling the
            # caller's bucket is not consumed, so a rejected request does not
            # also burn that caller's own budget.
            if tenant_bucket is not None and tenant_limit is not None:
                tenant_allowed, tenant_retry = await self.backend.check_and_record(
                    tenant_bucket, tenant_limit, self.window_seconds
                )
                if not tenant_allowed:
                    logger.warning(
                        "Tenant rate limit exceeded  tenant=%s  bucket=tenant  limit=%d",
                        tenant_id, tenant_limit,
                    )
                    from .exception_handler import denial as _denial

                    return _denial(
                        429,
                        "Tenant rate limit exceeded",
                        request,
                        headers={"Retry-After": str(tenant_retry)},
                        code="rate_limited",
                        details={
                            "tenant_id": str(tenant_id),
                            "scope": "tenant",
                            "limit": tenant_limit,
                        },
                    )

            caller_allowed, caller_retry = await self.backend.check_and_record(
                bucket, limit, self.window_seconds
            )
            if not caller_allowed:
                logger.warning(
                    "Tenant rate limit exceeded  tenant=%s  scope=%s  limit=%d",
                    tenant_id, scope_kind, limit,
                )
                from .exception_handler import denial as _denial

                return _denial(
                    429,
                    "Rate limit exceeded",
                    request,
                    headers={"Retry-After": str(caller_retry)},
                    code="rate_limited",
                    details={
                        "tenant_id": str(tenant_id) if tenant_id else None,
                        "scope": scope_kind,
                        "limit": limit,
                    },
                )
        except Exception as exc:
            # Fail open (documented): see the module docstring.
            self._backend_degraded(exc)
            return await call_next(request)

        response = await call_next(request)

        caller_remaining = await self._remaining(bucket, limit)
        tenant_remaining = (
            await self._remaining(tenant_bucket, tenant_limit)
            if tenant_bucket is not None and tenant_limit is not None
            else caller_remaining
        )
        response.headers[HEADER_LIMIT] = str(limit)
        response.headers[HEADER_REMAINING] = str(min(caller_remaining, tenant_remaining))
        response.headers[HEADER_RESET] = str(int(time.time()) + self.window_seconds)
        response.headers[HEADER_BY] = scope_kind
        return response
