import logging
import time
from collections import defaultdict
from functools import wraps

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from ..utils.path_redaction import safe_request_path

logger = logging.getLogger("vaeloom-api.middleware.rate_limit")

RATE_LIMIT_ATTR = "_rate_limit_config"
# Zero-trust: /metrics and /csrf-token are NOT skipped — unauthenticated
# token-exhaustion and metrics-scraping abuse are real. Health/docs stay open.
SKIP_PATHS = frozenset({"/health", "/health/ready", "/docs", "/openapi.json", "/redoc"})

API_KEY_HEADER = "X-API-Key"


def rate_limit(max_requests: int, window_seconds: int = 60):
    """Override the default rate limit for a specific endpoint."""
    def decorator(func):
        setattr(func, RATE_LIMIT_ATTR, (max_requests, window_seconds))
        @wraps(func)
        async def wrapper(*args, **kwargs):
            return await func(*args, **kwargs)
        return wrapper
    return decorator


def _resolve_rate_limit(endpoint) -> tuple[int, int] | None:
    """Walk through decorator wrappers to find a rate-limit override."""
    seen: set[int] = set()
    fn = endpoint
    while fn is not None and id(fn) not in seen:
        seen.add(id(fn))
        config = getattr(fn, RATE_LIMIT_ATTR, None)
        if config is not None:
            return config
        fn = getattr(fn, "__wrapped__", None)
    return None


class MemoryBackend:
    """In-memory sliding-window rate-limit store."""

    def __init__(self) -> None:
        self._buckets: dict[str, list[float]] = defaultdict(list)

    async def check_and_record(
        self, key: str, max_requests: int, window_seconds: int,
    ) -> tuple[bool, int]:
        now = time.time()
        cutoff = now - window_seconds
        timestamps = self._buckets[key]
        timestamps[:] = [t for t in timestamps if t > cutoff]

        if len(timestamps) >= max_requests:
            retry_after = int(window_seconds - (now - timestamps[0]))
            return False, max(1, retry_after)

        timestamps.append(now)
        return True, 0

    async def get_remaining(self, key: str, max_requests: int, window_seconds: int) -> int:
        now = time.time()
        cutoff = now - window_seconds
        timestamps = [t for t in self._buckets.get(key, []) if t > cutoff]
        return max(0, max_requests - len(timestamps))


class RedisBackend:
    """Redis-backed sliding-window rate-limit store (sorted sets)."""

    def __init__(self, redis_url: str) -> None:
        import redis.asyncio as aioredis
        self._redis = aioredis.from_url(redis_url, decode_responses=True)

    async def check_and_record(
        self, key: str, max_requests: int, window_seconds: int,
    ) -> tuple[bool, int]:
        now = time.time()
        min_score = now - window_seconds

        await self._redis.zremrangebyscore(key, 0, min_score)
        count = await self._redis.zcard(key)

        if count >= max_requests:
            oldest = await self._redis.zrange(key, 0, 0, withscores=True)
            retry_after = oldest[0][1] - min_score if oldest else window_seconds
            return False, max(1, int(retry_after))

        pipe = self._redis.pipeline()
        pipe.zadd(key, {str(now): now})
        pipe.expire(key, window_seconds)
        await pipe.execute()
        return True, 0

    async def get_remaining(self, key: str, max_requests: int, window_seconds: int) -> int:
        try:
            now = time.time()
            min_score = now - window_seconds
            await self._redis.zremrangebyscore(key, 0, min_score)
            count = await self._redis.zcard(key)
            return max(0, max_requests - count)
        except Exception:
            return max_requests



class APIKeyRateLimiter:
    """Aggregate (cross-route) budget for one API key.

    The bucket is keyed by the **digest** of the key: the raw key is a secret
    and must never appear in a Redis key or a metric label.

    ``key_prefix`` lets the caller choose the namespace. The inner tenant
    limiter (A6) uses ``rl:{tenant_id}:api_key`` so the key budget lives in
    the same namespace as the other tenant budgets; the default
    (``apikey``) keeps the standalone helper usable on its own.

    This limiter is enforced **after** Auth has validated the key. Before
    that, the presented key is not an identity — it is a string the caller
    chose — and a bucket keyed by it could be minted by rotation.
    """

    def __init__(
        self,
        backend,
        api_key_limit: int,
        window_seconds: int = 60,
        key_prefix: str = "apikey",
    ):
        self._backend = backend
        self._api_key_limit = api_key_limit
        self._window_seconds = window_seconds
        self._key_prefix = key_prefix

    async def check(self, api_key_digest: str) -> tuple[bool, int]:
        key = f"{self._key_prefix}:{api_key_digest}"
        return await self._backend.check_and_record(key, self._api_key_limit, self._window_seconds)

    @staticmethod
    def digest(api_key: str) -> str:
        import hashlib

        return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]


class RateLimitMiddleware(BaseHTTPMiddleware):
    """The outer IP flood limiter.

    Identity is the client address and nothing else. This middleware runs
    before Auth, so any credential on the request is unvalidated: putting it
    in the bucket key let a caller mint a fresh bucket per request by
    rotating the header (T6/L-53/N3). The per-caller budgets live in the
    inner tenant limiter, which runs after Auth and can trust the identity
    it resolves.

    The API-key budget (``APIKeyRateLimiter``) is enforced by that inner
    limiter too, for the same reason — an unvalidated key is not an identity.
    """

    def __init__(
        self,
        app,
        requests_per_minute: int = 60,
        window_seconds: int = 60,
        redis_url: str | None = None,
    ):
        super().__init__(app)
        self.default_max_requests = requests_per_minute
        self.default_window_seconds = window_seconds
        self.backend = RedisBackend(redis_url) if redis_url else MemoryBackend()
        self._backend_degraded_logged = False

    def _backend_degraded(self, exc: Exception) -> None:
        """Fail-open telemetry: warn loudly (once per process) + metric."""
        if not self._backend_degraded_logged:
            logger.warning("Rate-limit store unavailable, failing OPEN: %s", exc)
            self._backend_degraded_logged = True
        try:
            from ..infrastructure.metrics import inc_rate_limit_degraded  # type: ignore
            inc_rate_limit_degraded()
        except Exception:
            pass

    def _resolve_endpoint_limit(self, request: Request) -> tuple[tuple[int, int] | None, str | None]:
        """Find the decorated limit and the route's path template for a request.

        Returns `(config, route_path)`. `route_path` is the full registered pattern
        (`/api/v1/documents/{document_id}`), not the concrete URL, and callers must
        use it for bucketing.

        `BaseHTTPMiddleware.dispatch` runs before Starlette routes the request, so
        `scope["route"]` is still None here. Two shapes have to be handled:

        * A plain `APIRoute`, matched with its own `.matches`.
        * The lazy `_IncludedRouter` wrapper FastAPI 0.141 puts around every
          `include_router`. It has no `.endpoint` and its children's `path` is
          relative to the router, with the include prefix held separately on
          `include_context.prefix`. Its own `_match` is what Starlette calls during
          routing, so it is used here to stay faithful to real dispatch.

        The previous implementation only handled the first shape, so no
        `@rate_limit` on an included router was ever enforced: the platform default
        applied instead while the response header advertised the decorator value.
        """
        route = request.scope.get("route")
        if route is not None:
            endpoint = getattr(route, "endpoint", None)
            if endpoint is not None:
                config = _resolve_rate_limit(endpoint)
                if config:
                    return config, getattr(route, "path", None)

        app = getattr(request, "app", None)
        for r in getattr(app, "routes", None) or []:
            wrapper_match = getattr(r, "_match", None)
            if wrapper_match is not None:
                prefix = ""
                ctx = getattr(r, "include_context", None)
                if ctx is not None:
                    prefix = getattr(ctx, "prefix", "") or ""
                try:
                    matched = wrapper_match(request.scope)
                except Exception:
                    continue
                if not matched:
                    continue
                match, _child_scope, child_route = matched[0], matched[1], matched[2]
                if getattr(match, "name", None) != "FULL":
                    continue
                endpoint = getattr(child_route, "endpoint", None)
                if endpoint is None:
                    continue
                config = _resolve_rate_limit(endpoint)
                if config:
                    return config, f"{prefix}{getattr(child_route, 'path', '')}"
                continue

            matches = getattr(r, "matches", None)
            if matches is None:
                continue
            try:
                match, _ = r.matches(request.scope)
            except Exception:
                continue
            if getattr(match, "name", None) != "FULL":
                continue
            endpoint = getattr(r, "endpoint", None)
            if endpoint is None:
                continue
            config = _resolve_rate_limit(endpoint)
            if config:
                return config, getattr(r, "path", None)

        return None, None

    def _get_limits(self, request: Request) -> tuple[int, int]:
        config, _route_path = self._resolve_endpoint_limit(request)
        if config:
            return config
        return self.default_max_requests, self.default_window_seconds

    def _bucket_segment(self, request: Request, route_path: str | None) -> str:
        """Stable identity for rate-limit bucketing.

        The route's path template is used in preference to the concrete URL so that
        parameterised routes share one bucket. Keying on the concrete path would
        give every distinct document/workspace id its own counter, making a
        per-endpoint limit trivially bypassable by varying the id.
        """
        return route_path or request.url.path

    async def _add_rate_limit_headers(
        self,
        request: Request,
        response: Response,
        client_key: str,
        route_path: str | None,
        limit: int | None = None,
        scope: str | None = None,
    ) -> None:
        # A6: the tenant limiter (inner) already published the canonical
        # headers for this request, and its numbers are the tighter, tenant
        # scoped contract. The outer flood guard must not overwrite them with
        # its own per-route budget.
        if "X-RateLimit-Limit" in response.headers:
            return
        default_max, default_window = self._get_limits(request)
        max_req = limit if limit is not None else default_max
        window_sec = default_window
        key = f"rl:{client_key}:{self._bucket_segment(request, route_path)}"
        if hasattr(self.backend, "get_remaining"):
            try:
                remaining = await self.backend.get_remaining(key, max_req, window_sec)
            except Exception:
                remaining = max_req
        else:
            timestamps = getattr(self.backend, "_buckets", {}).get(key, [])
            remaining = max(0, max_req - len(timestamps))
        reset_time = int(time.time()) + window_sec
        response.headers["X-RateLimit-Limit"] = str(max_req)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-RateLimit-Reset"] = str(reset_time)
        response.headers["X-RateLimit-By"] = scope or "ip"

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path in SKIP_PATHS:
            return await call_next(request)

        if request.method == "OPTIONS":
            return await call_next(request)

        # This middleware is the OUTERMOST guard, so it runs before Auth has
        # resolved who the caller is: a presented Authorization header is not
        # a validated identity here. Keying on it let a caller mint unlimited
        # buckets by rotating the header (T6), so the bucket identity is the
        # client address. Per-user isolation is provided by the tenant
        # limiter, which runs after Auth (A6).
        client_key: str = request.client.host if request.client else "unknown"
        max_req, window_sec = self._get_limits(request)
        _config, route_path = self._resolve_endpoint_limit(request)
        key = f"rl:{client_key}:{self._bucket_segment(request, route_path)}"

        try:
            allowed, retry_after = await self.backend.check_and_record(key, max_req, window_sec)
        except Exception as exc:
            # Enterprise trade-off (documented): a dead rate-limit store must
            # not take down the API (auth + WAF still protect). Fail OPEN with
            # a loud warning + metric, never 500. Non-local boot already
            # requires Redis, so this path means an outage, not misconfig.
            self._backend_degraded(exc)
            return await call_next(request)

        if not allowed:
            logger.warning(
                "Rate limit exceeded  client=%s  path=%s  limit=%d  window=%ds",
                client_key, safe_request_path(request), max_req, window_sec,
            )
            from .exception_handler import denial as _denial

            return _denial(429, "Rate limit exceeded", request,
                           headers={"Retry-After": str(retry_after)})

        response = await call_next(request)
        await self._add_rate_limit_headers(
            request, response, client_key, route_path, limit=max_req, scope="ip"
        )
        return response
