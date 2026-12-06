"""The API-key budget: where it lives and why.

An API key is a caller identity, but it is only an identity **after** the
auth layer has matched it against a stored hash. The outer rate limiter runs
before auth, so a key presented there is a string the caller chose — keying
a bucket on it lets the caller mint a fresh bucket per request by rotating
the key (T6/L-53/N3).

The key budget therefore lives in the inner tenant limiter, which runs after
auth and can trust the identity it resolves. These tests pin both halves:
the outer limiter refuses to key on a credential, and the inner limiter
enforces the key's own budget.
"""

import pytest
from unittest.mock import AsyncMock, MagicMock

from fastapi import Request
from starlette.responses import Response

from api.middleware.rate_limit import APIKeyRateLimiter, MemoryBackend, RateLimitMiddleware
from api.middleware.tenant_rate_limit import TenantRateLimitMiddleware


class TestAPIKeyRateLimiter:
    @pytest.mark.asyncio
    async def test_allows_under_limit(self):
        backend = MemoryBackend()
        limiter = APIKeyRateLimiter(backend, api_key_limit=5, window_seconds=60)
        allowed, retry_after = await limiter.check("key-123")
        assert allowed is True
        assert retry_after == 0

    @pytest.mark.asyncio
    async def test_rejects_over_limit(self):
        backend = MemoryBackend()
        limiter = APIKeyRateLimiter(backend, api_key_limit=2, window_seconds=60)
        await limiter.check("key-over")
        await limiter.check("key-over")
        allowed, retry_after = await limiter.check("key-over")
        assert allowed is False
        assert retry_after > 0

    @pytest.mark.asyncio
    async def test_independent_keys(self):
        backend = MemoryBackend()
        limiter = APIKeyRateLimiter(backend, api_key_limit=2, window_seconds=60)
        await limiter.check("key-a")
        await limiter.check("key-a")
        allowed_a, _ = await limiter.check("key-a")
        assert allowed_a is False
        allowed_b, _ = await limiter.check("key-b")
        assert allowed_b is True

    @pytest.mark.asyncio
    async def test_sliding_window_expires(self):
        backend = MemoryBackend()
        limiter = APIKeyRateLimiter(backend, api_key_limit=2, window_seconds=0.1)
        await limiter.check("key-slide")
        await limiter.check("key-slide")
        import time
        time.sleep(0.15)
        allowed, _ = await limiter.check("key-slide")
        assert allowed is True

    @pytest.mark.asyncio
    async def test_two_keys_behind_one_address_have_separate_buckets(self):
        """The bucket is the key, not the address."""
        backend = MemoryBackend()
        limiter = APIKeyRateLimiter(backend, api_key_limit=2, window_seconds=60)
        await limiter.check("key-a")
        await limiter.check("key-a")
        allowed_a, _ = await limiter.check("key-a")
        assert allowed_a is False

        allowed_b, _ = await limiter.check("key-b")
        assert allowed_b is True

    @pytest.mark.asyncio
    async def test_the_bucket_name_carries_the_digest_not_the_key(self):
        backend = MemoryBackend()
        limiter = APIKeyRateLimiter(backend, api_key_limit=5, window_seconds=60)
        raw = "vael_super-secret-key-value"
        digest = APIKeyRateLimiter.digest(raw)
        assert raw not in digest

        await limiter.check(digest)
        assert any("vael_super-secret" not in key for key in backend._buckets)
        assert any(key.endswith(digest) for key in backend._buckets)


class TestOuterLimiterDoesNotKeyOnCredentials:
    """The outer limiter runs before auth: it may not trust a credential."""

    @staticmethod
    def _request(headers: dict, host: str = "10.0.0.1", path: str = "/api/v1/test"):
        request = MagicMock(spec=Request)
        request.url.path = path
        request.state.user_id = None
        request.client.host = host
        request.headers = headers
        request.scope = {}
        return request

    @pytest.mark.asyncio
    async def test_a_presented_api_key_does_not_create_its_own_outer_bucket(self):
        app = MagicMock()
        middleware = RateLimitMiddleware(app, requests_per_minute=100)
        backend = middleware.backend

        call_next = AsyncMock(return_value=Response())
        await middleware.dispatch(
            self._request({"X-API-Key": "vael_" + "a" * 32}), call_next
        )

        # One bucket: the client address. The key is not in it.
        assert len(backend._buckets) == 1
        bucket_key = next(iter(backend._buckets))
        assert "vael_" not in bucket_key
        assert "10.0.0.1" in bucket_key

    @pytest.mark.asyncio
    async def test_rotating_bearer_headers_share_one_bucket(self):
        """The defect T6 pins: rotating the header must not mint buckets."""
        app = MagicMock()
        middleware = RateLimitMiddleware(app, requests_per_minute=100)
        backend = middleware.backend

        call_next = AsyncMock(return_value=Response())
        for _ in range(5):
            await middleware.dispatch(
                self._request({"Authorization": f"Bearer {id(object())}"}), call_next
            )

        assert len(backend._buckets) == 1

    @pytest.mark.asyncio
    async def test_the_same_address_is_one_bucket_across_credentials(self):
        app = MagicMock()
        middleware = RateLimitMiddleware(app, requests_per_minute=100)
        backend = middleware.backend

        call_next = AsyncMock(return_value=Response())
        await middleware.dispatch(self._request({"Authorization": "Bearer a"}), call_next)
        await middleware.dispatch(self._request({"X-API-Key": "vael_" + "b" * 32}), call_next)

        assert len(backend._buckets) == 1


class TestInnerLimiterOwnsTheKeyBudget:
    @pytest.mark.asyncio
    async def test_the_key_budget_is_enforced_after_the_key_is_validated(self):
        """The inner limiter charges a validated key against its own bucket."""
        backend = MemoryBackend()
        middleware = TenantRateLimitMiddleware(
            MagicMock(), backend=backend, window_seconds=60, api_key_limit=2
        )

        request = MagicMock(spec=Request)
        request.url.path = "/api/v1/test"
        request.method = "GET"
        request.state.tenant_id = "tenant-1"
        request.state.user_id = "user-1"
        request.state.api_key_id = "key-1"
        request.state.tenant_plan = "free"
        request.state.tenant_settings = None
        request.client.host = "10.0.0.1"
        request.headers = {"X-API-Key": "vael_" + "c" * 32}
        request.scope = {}

        call_next = AsyncMock(return_value=Response())
        first = await middleware.dispatch(request, call_next)
        second = await middleware.dispatch(request, call_next)
        third = await middleware.dispatch(request, call_next)

        assert first.status_code == 200
        assert second.status_code == 200
        assert third.status_code == 429

        # The bucket is tenant-scoped and keyed by the key's digest.
        assert any(key.startswith("rl:tenant-1:api_key:") for key in backend._buckets)
        assert all("vael_" not in key for key in backend._buckets)

    @pytest.mark.asyncio
    async def test_two_keys_behind_one_address_have_separate_budgets(self):
        backend = MemoryBackend()
        middleware = TenantRateLimitMiddleware(
            MagicMock(), backend=backend, window_seconds=60, api_key_limit=1
        )

        def make_request(raw_key: str, key_id: str):
            request = MagicMock(spec=Request)
            request.url.path = "/api/v1/test"
            request.method = "GET"
            request.state.tenant_id = "tenant-1"
            request.state.user_id = "user-1"
            request.state.api_key_id = key_id
            request.state.tenant_plan = "free"
            request.state.tenant_settings = None
            request.client.host = "10.0.0.1"
            request.headers = {"X-API-Key": raw_key}
            request.scope = {}
            return request

        call_next = AsyncMock(return_value=Response())
        key_a = "vael_" + "a" * 32
        key_b = "vael_" + "b" * 32

        assert (await middleware.dispatch(make_request(key_a, "key-a"), call_next)).status_code == 200
        assert (await middleware.dispatch(make_request(key_a, "key-a"), call_next)).status_code == 429
        assert (await middleware.dispatch(make_request(key_b, "key-b"), call_next)).status_code == 200

    @pytest.mark.asyncio
    async def test_configurable_api_key_limit(self):
        middleware = TenantRateLimitMiddleware(
            MagicMock(), backend=MemoryBackend(), api_key_limit=500
        )
        assert middleware.api_key_limit == 500
