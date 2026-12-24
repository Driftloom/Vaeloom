"""A6 — tenant-scoped rate limiting.

The tenant limiter runs inside Auth and Tenant, so it knows the tenant. It
enforces two budgets:

* per caller (``rl:{tenant}:user:{id}``) — one member cannot consume the
  tenant's capacity;
* per tenant (``rl:{tenant}:tenant``) — the aggregate ceiling.

The numbers come from the tenant's plan, and a tenant can override them with
its own entitlements. The tests set explicit entitlements so the ceilings are
small and deterministic, instead of depending on the plan defaults.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from api.models.schema import Tenant, User

PASSWORD = "StrongPassword123!"


async def _signup(client: AsyncClient, email: str) -> dict:
    res = await client.post(
        "/api/v1/auth/signup",
        json={"email": email, "password": PASSWORD, "display_name": "Rate User"},
    )
    assert res.status_code == 201, res.text
    return res.json()


async def _tenant_for(db_session, email: str) -> Tenant:
    user = (
        await db_session.execute(select(User).where(User.email == email))
    ).scalar_one()
    tenant = await db_session.get(Tenant, user.tenant_id)
    assert tenant is not None
    return tenant


async def _entitle(db_session, tenant: Tenant, **limits: int) -> None:
    tenant.settings = {"rate_limits": dict(limits)}
    await db_session.commit()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestCallerBudget:
    async def test_caller_bucket_returns_429_with_headers(self, client: AsyncClient, db_session):
        email = "rl-caller@vaeloom.test"
        signup = await _signup(client, email)
        tenant = await _tenant_for(db_session, email)
        await _entitle(db_session, tenant, per_user_per_minute=2, tenant_per_minute=100)

        ok = await client.get("/api/v1/auth/me", headers=_auth(signup["access_token"]))
        assert ok.status_code == 200, ok.text
        assert ok.headers["X-RateLimit-Limit"] == "2"
        assert ok.headers["X-RateLimit-By"] == "user"
        assert int(ok.headers["X-RateLimit-Remaining"]) == 1
        assert int(ok.headers["X-RateLimit-Reset"]) > 0

        second = await client.get("/api/v1/auth/me", headers=_auth(signup["access_token"]))
        assert second.status_code == 200, second.text
        assert int(second.headers["X-RateLimit-Remaining"]) == 0

        third = await client.get("/api/v1/auth/me", headers=_auth(signup["access_token"]))
        assert third.status_code == 429, third.text
        body = third.json()
        assert body["error"]["code"] == "rate_limited"
        assert body["error"]["details"]["scope"] == "user"
        assert third.headers.get("Retry-After")

    async def test_one_member_cannot_exhaust_the_tenant(
        self, client: AsyncClient, db_session
    ):
        """A caller at their ceiling does not consume the tenant's budget."""
        email_a = "rl-member-a@vaeloom.test"
        email_b = "rl-member-b@vaeloom.test"
        signup_a = await _signup(client, email_a)
        signup_b = await _signup(client, email_b)
        tenant_a = await _tenant_for(db_session, email_a)

        # Put both members in one tenant so they share the tenant budget.
        user_b = (
            await db_session.execute(select(User).where(User.email == email_b))
        ).scalar_one()
        user_b.tenant_id = tenant_a.id
        await db_session.commit()
        await _entitle(db_session, tenant_a, per_user_per_minute=1, tenant_per_minute=10)

        first = await client.get("/api/v1/auth/me", headers=_auth(signup_a["access_token"]))
        assert first.status_code == 200, first.text
        blocked = await client.get("/api/v1/auth/me", headers=_auth(signup_a["access_token"]))
        assert blocked.status_code == 429

        # The other member still has their own budget.
        other = await client.get("/api/v1/auth/me", headers=_auth(signup_b["access_token"]))
        assert other.status_code == 200, other.text
        assert other.headers["X-RateLimit-By"] == "user"

    async def test_api_key_gets_its_own_budget(self, client: AsyncClient, db_session):
        """A validated API key is a caller identity with its own budget."""
        email = "rl-apikey@vaeloom.test"
        signup = await _signup(client, email)
        tenant = await _tenant_for(db_session, email)
        await _entitle(db_session, tenant, per_user_per_minute=5, tenant_per_minute=100)

        created = await client.post(
            "/api/v1/api-keys",
            json={"name": "test key"},
            headers=_auth(signup["access_token"]),
        )
        assert created.status_code == 201, created.text
        raw_key = created.json()["key"]
        assert raw_key.startswith("vael_")

        res = await client.get(
            "/api/v1/auth/me",
            headers={"X-API-Key": raw_key},
        )
        assert res.status_code == 200, res.text
        assert res.headers["X-RateLimit-By"] == "api_key"
        # The API-key budget is its own contract (500/min by default), not
        # the plan's per-user quota.
        assert res.headers["X-RateLimit-Limit"] == "500"

    async def test_api_key_scope_is_hashed(self, client: AsyncClient, db_session):
        """The bucket name must never contain the raw key."""
        from api.middleware.tenant_rate_limit import TenantRateLimitMiddleware

        raw_key = "vael_super-secret-api-key-value"
        request = _FakeRequest({"X-API-Key": raw_key}, "user-1", api_key_id="key-1")
        scope_key, kind = TenantRateLimitMiddleware._scope_for(request)
        assert kind == "api_key"
        assert raw_key not in scope_key
        assert scope_key.startswith("api_key:")
        assert scope_key != raw_key

    async def test_an_unvalidated_key_is_not_an_identity(self):
        """A key the auth layer never validated must not mint a bucket.

        The scope comes from ``request.state.api_key_id``, which the auth
        middleware sets only after the key matched a stored hash. A request
        that merely *presents* a key keeps the user scope.
        """
        from api.middleware.tenant_rate_limit import TenantRateLimitMiddleware

        request = _FakeRequest({"X-API-Key": "vael_super-secret-api-key-value"}, "user-1")
        scope_key, kind = TenantRateLimitMiddleware._scope_for(request)
        assert kind == "user"
        assert scope_key == "user:user-1"


class _FakeRequest:
    """Minimal request stand-in for the scope helper."""

    def __init__(self, headers: dict, user_id: str | None, api_key_id: str | None = None):
        self.headers = headers
        self.state = type(
            "S",
            (),
            {"user_id": user_id, "api_key_id": api_key_id},
        )()


class TestTenantBudget:
    async def test_tenant_aggregate_ceiling(self, client: AsyncClient, db_session):
        email_a = "rl-tenant-a@vaeloom.test"
        email_b = "rl-tenant-b@vaeloom.test"
        signup_a = await _signup(client, email_a)
        signup_b = await _signup(client, email_b)
        tenant_a = await _tenant_for(db_session, email_a)

        user_b = (
            await db_session.execute(select(User).where(User.email == email_b))
        ).scalar_one()
        user_b.tenant_id = tenant_a.id
        await db_session.commit()
        await _entitle(db_session, tenant_a, per_user_per_minute=100, tenant_per_minute=2)

        first = await client.get("/api/v1/auth/me", headers=_auth(signup_a["access_token"]))
        assert first.status_code == 200, first.text
        second = await client.get("/api/v1/auth/me", headers=_auth(signup_b["access_token"]))
        assert second.status_code == 200, second.text

        third = await client.get("/api/v1/auth/me", headers=_auth(signup_a["access_token"]))
        assert third.status_code == 429, third.text
        body = third.json()
        assert body["error"]["code"] == "rate_limited"
        assert body["error"]["details"]["scope"] == "tenant"

    async def test_public_requests_are_not_tenant_limited(self, client: AsyncClient):
        """No tenant context → the outer flood limiter owns the request."""
        res = await client.get("/health")
        assert res.status_code == 200, res.text
        assert "X-RateLimit-By" not in res.headers


class TestPlanQuotas:
    def test_plan_defaults_and_entitlement_overrides(self):
        from api.services.tenant_rate_limits import resolve_quota

        free = resolve_quota("free")
        assert free.per_user < free.per_tenant
        assert free.source == "plan"

        enterprise = resolve_quota("enterprise")
        assert enterprise.per_user > free.per_user
        assert enterprise.per_tenant > free.per_tenant

        overridden = resolve_quota("enterprise", {"rate_limits": {"per_user_per_minute": 7}})
        assert overridden.per_user == 7
        assert overridden.source == "entitlement"

        unknown = resolve_quota("not-a-plan")
        assert unknown.source == "fallback"
        assert unknown.per_user == free.per_user

    def test_invalid_entitlement_falls_back(self):
        from api.services.tenant_rate_limits import resolve_quota

        quota = resolve_quota("pro", {"rate_limits": {"per_user_per_minute": "nonsense"}})
        assert quota.per_user > 0
        assert quota.source == "entitlement"

        zero = resolve_quota("pro", {"rate_limits": {"tenant_per_minute": 0}})
        assert zero.per_tenant > 0


class TestFailOpen:
    @staticmethod
    def _broken_backend():
        class BrokenBackend:
            async def check_and_record(self, *args, **kwargs):
                raise RuntimeError("redis is down")

            async def get_remaining(self, *args, **kwargs):
                raise RuntimeError("redis is down")

        return BrokenBackend()

    @staticmethod
    def _app_with_broken_store():
        from starlette.applications import Starlette
        from starlette.middleware.base import BaseHTTPMiddleware
        from starlette.responses import JSONResponse
        from starlette.routing import Route

        from api.middleware.tenant_rate_limit import TenantRateLimitMiddleware

        class StateSeeder(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                # Outermost: the limiter reads the tenant from request.state.
                request.state.tenant_id = "tenant-1"
                request.state.tenant_plan = "free"
                request.state.tenant_settings = None
                return await call_next(request)

        async def endpoint(request):
            return JSONResponse({"ok": True})

        app = Starlette(routes=[Route("/x", endpoint)])
        app.add_middleware(
            TenantRateLimitMiddleware,
            backend=TestFailOpen._broken_backend(),
            window_seconds=60,
        )
        app.add_middleware(StateSeeder)
        return app

    async def test_a_dead_store_does_not_break_the_request(self):
        """Documented availability choice: the limiter fails open."""
        from httpx import ASGITransport

        app = self._app_with_broken_store()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/x")

        assert res.status_code == 200, res.text
        assert res.json() == {"ok": True}

    async def test_a_dead_store_does_not_rate_limit(self):
        """Same choice, seen from the response: no 429 from a dead store."""
        from httpx import ASGITransport

        app = self._app_with_broken_store()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            for _ in range(5):
                res = await ac.get("/x")
                assert res.status_code == 200, res.text
                assert "X-RateLimit-Limit" not in res.headers
