"""A0.4: SCIM token minting is a tenant-admin operation, not a public one.

``/scim`` is a public prefix because RFC 7644 clients authenticate with a SCIM
bearer token that the product auth middleware does not understand. That prefix
must not cover the management endpoint that *issues* those tokens: an anonymous
caller could otherwise mint a credential for any tenant by guessing its id.

Contract pinned here:

* anonymous ``POST /scim/tokens`` → 401 from the auth middleware;
* a member (non-admin) → 403;
* an admin mints for their own tenant only, derived from the authenticated
  context — a supplied ``tenant_id`` for another tenant → 403;
* a caller with no tenant cannot mint at all;
* ``/scim/v2/*`` stays public to the middleware so its own SCIM 401 contract is
  preserved.
"""

import uuid

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from api.database import get_db
from api.dependencies import get_current_user, get_membership_roles
from api.middleware.auth import AuthMiddleware
from api.models.schema import Tenant
from api.services.scim import ScimError, router as scim_router, scim_exception_handler


async def _tenant(db_session) -> Tenant:
    tenant = Tenant(
        name="SCIM Test",
        slug=f"scim-{uuid.uuid4().hex[:8]}",
        status="ACTIVE",
    )
    db_session.add(tenant)
    await db_session.flush()
    return tenant


def _management_app(db_session, user: dict | None, roles: list[str] | None) -> FastAPI:
    app = FastAPI()
    app.include_router(scim_router, prefix="/scim")
    app.add_exception_handler(ScimError, scim_exception_handler)

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_membership_roles] = lambda: roles or []
    return app


def _middleware_app(db_session) -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        AuthMiddleware,
        session_factory=async_sessionmaker(db_session.bind, expire_on_commit=False),
    )
    app.include_router(scim_router, prefix="/scim")
    app.add_exception_handler(ScimError, scim_exception_handler)

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    return app


async def _post(app: FastAPI, path: str, **kwargs):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        return await ac.post(path, **kwargs)


class TestScimTokenMintingAuth:
    async def test_anonymous_is_rejected_by_the_middleware(self, db_session):
        app = _middleware_app(db_session)
        res = await _post(app, "/scim/tokens?name=ci")

        assert res.status_code == 401

    async def test_scim_protocol_path_stays_public_to_the_middleware(self, db_session):
        """The narrow exception must not make /scim/v2 require a user JWT."""
        app = _middleware_app(db_session)
        res = await _post(
            app,
            "/scim/v2/Users",
            json={"schemas": [], "userName": "anon@example.com"},
        )

        assert res.status_code == 401
        assert res.headers["content-type"].startswith("application/scim+json")

    async def test_member_cannot_mint(self, db_session):
        tenant = await _tenant(db_session)
        app = _management_app(
            db_session,
            {"sub": str(uuid.uuid4()), "tenant_id": str(tenant.id)},
            ["member"],
        )
        res = await _post(app, "/scim/tokens?name=ci")

        assert res.status_code == 403

    async def test_admin_mints_for_own_tenant(self, db_session):
        tenant = await _tenant(db_session)
        app = _management_app(
            db_session,
            {"sub": str(uuid.uuid4()), "tenant_id": str(tenant.id)},
            ["admin"],
        )
        res = await _post(app, "/scim/tokens?name=ci")

        assert res.status_code == 201
        body = res.json()
        assert body["tenant_id"] == str(tenant.id)
        assert body["token"].startswith("scim_")

    async def test_cross_tenant_mint_is_denied(self, db_session):
        caller_tenant = await _tenant(db_session)
        other_tenant = uuid.uuid4()
        app = _management_app(
            db_session,
            {"sub": str(uuid.uuid4()), "tenant_id": str(caller_tenant.id)},
            ["admin"],
        )
        res = await _post(app, f"/scim/tokens?tenant_id={other_tenant}&name=ci")

        assert res.status_code == 403

    async def test_admin_without_a_tenant_cannot_mint(self, db_session):
        app = _management_app(
            db_session,
            {"sub": str(uuid.uuid4())},
            ["admin"],
        )
        res = await _post(app, "/scim/tokens?name=ci")

        assert res.status_code == 403
