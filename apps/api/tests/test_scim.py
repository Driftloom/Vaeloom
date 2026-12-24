import os
import uuid

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select

from api.database import get_db
from api.models.schema import Tenant, User
from api.services.scim import (
    ScimError,
    router as scim_router,
    scim_exception_handler,
    verify_scim_token,
)

pytestmark = pytest.mark.asyncio

TEST_TOKEN = "test-scim-token-123"
SCIM_TENANT_ID = uuid.UUID("00000000-0000-0000-0000-00000000c1c1")


@pytest.fixture(autouse=True)
async def _set_scim_token(monkeypatch, db_session):
    monkeypatch.setenv("SCIM_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("SCIM_TENANT_ID", str(SCIM_TENANT_ID))
    db_session.add(Tenant(id=SCIM_TENANT_ID, name="SCIM Tenant", slug="scim-tenant"))
    await db_session.flush()


def _build_app(db_session):
    app = FastAPI()
    app.include_router(scim_router, prefix="/scim")
    app.add_exception_handler(ScimError, scim_exception_handler)

    async def override_get_db():
        yield db_session
    app.dependency_overrides[get_db] = override_get_db

    return app


AUTH_HEADER = {"Authorization": f"Bearer {TEST_TOKEN}"}


class TestCreateUser:
    async def test_creates_user(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.post("/scim/v2/Users", json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "jane@example.com",
                "name": {"formatted": "Jane Doe", "familyName": "Doe", "givenName": "Jane"},
                "active": True,
            }, headers=AUTH_HEADER)
            assert res.status_code == 201, res.text
            data = res.json()
            assert data["userName"] == "jane@example.com"
            assert data["active"] is True

    async def test_rejects_duplicate(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            payload = {
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "dup@example.com",
                "active": True,
            }
            res1 = await ac.post("/scim/v2/Users", json=payload, headers=AUTH_HEADER)
            assert res1.status_code == 201
            res2 = await ac.post("/scim/v2/Users", json=payload, headers=AUTH_HEADER)
            assert res2.status_code == 409

    async def test_requires_auth(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.post("/scim/v2/Users", json={"userName": "u@example.com", "schemas": []})
            assert res.status_code == 401


class TestListUsers:
    async def test_lists_all_users(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            await ac.post("/scim/v2/Users", json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "a@example.com", "active": True,
            }, headers=AUTH_HEADER)
            await ac.post("/scim/v2/Users", json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "b@example.com", "active": True,
            }, headers=AUTH_HEADER)
            res = await ac.get("/scim/v2/Users", headers=AUTH_HEADER)
            assert res.status_code == 200
            data = res.json()
            assert data["totalResults"] == 2


class TestGetUser:
    async def test_gets_user(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            create = await ac.post("/scim/v2/Users", json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "get@example.com", "active": True,
            }, headers=AUTH_HEADER)
            uid = create.json()["id"]
            res = await ac.get(f"/scim/v2/Users/{uid}", headers=AUTH_HEADER)
            assert res.status_code == 200
            assert res.json()["userName"] == "get@example.com"

    async def test_404(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get(f"/scim/v2/Users/{uuid.uuid4()}", headers=AUTH_HEADER)
            assert res.status_code == 404


class TestUpdateUser:
    async def test_put_updates_user(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            create = await ac.post("/scim/v2/Users", json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "old@example.com", "active": True,
            }, headers=AUTH_HEADER)
            uid = create.json()["id"]
            res = await ac.put(f"/scim/v2/Users/{uid}", json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "new@example.com",
                "name": {"formatted": "New Name"},
                "active": False,
            }, headers=AUTH_HEADER)
            assert res.status_code == 200
            assert res.json()["userName"] == "new@example.com"
            assert res.json()["active"] is False


class TestPatchUser:
    async def test_patch_active(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            create = await ac.post("/scim/v2/Users", json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "patch@example.com", "active": True,
            }, headers=AUTH_HEADER)
            uid = create.json()["id"]
            res = await ac.patch(f"/scim/v2/Users/{uid}", json={
                "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
                "Operations": [{"op": "replace", "path": "active", "value": False}],
            }, headers=AUTH_HEADER)
            assert res.status_code == 200
            assert res.json()["active"] is False


class TestDeleteUser:
    async def test_soft_deletes(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            create = await ac.post("/scim/v2/Users", json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "del@example.com", "active": True,
            }, headers=AUTH_HEADER)
            uid = create.json()["id"]
            res = await ac.delete(f"/scim/v2/Users/{uid}", headers=AUTH_HEADER)
            assert res.status_code == 204

            result = await db_session.execute(select(User).where(User.id == uuid.UUID(uid)))
            user = result.scalar_one()
            assert user.status == "INACTIVE"


class TestGlobalTokenBinding:
    """A global SCIM token must name exactly one tenant (A0.4).

    Unbound, ``tenant_id`` was ``None`` and every query skipped its tenant
    filter — one token could write across all tenants.
    """

    async def test_unbound_global_token_is_rejected(self, db_session, monkeypatch):
        monkeypatch.delenv("SCIM_TENANT_ID")
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/scim/v2/Users", headers=AUTH_HEADER)

        assert res.status_code == 401
        assert res.headers["content-type"].startswith("application/scim+json")
        assert "not bound to a tenant" in res.json()["detail"]

    async def test_bound_global_token_resolves_its_tenant(self, db_session):
        result = await verify_scim_token(authorization=f"Bearer {TEST_TOKEN}", db=db_session)

        assert result == {"tenant_id": str(SCIM_TENANT_ID)}

    async def test_per_tenant_token_resolves_its_tenant(self, db_session):
        import hashlib

        from api.models.schema import TenantScimToken

        raw = "scim_tenant_specific_token"
        db_session.add(
            TenantScimToken(
                tenant_id=SCIM_TENANT_ID,
                token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                name="tenant token",
            )
        )
        await db_session.flush()

        result = await verify_scim_token(authorization=f"Bearer {raw}", db=db_session)

        assert result == {"tenant_id": str(SCIM_TENANT_ID)}


class TestScimErrorContract:
    """RFC 7644 §3.12 — SCIM never emits the product envelope (A0.2)."""

    async def test_anonymous_is_rfc7644(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/scim/v2/Users")
        assert res.status_code == 401
        assert res.headers["content-type"].startswith("application/scim+json")
        body = res.json()
        assert body["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]
        assert body["status"] == "401"
        assert body["detail"] == "Missing Authorization header"
        assert "error" not in body

    async def test_duplicate_is_uniqueness(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            payload = {
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": "rfc@example.com",
                "active": True,
            }
            first = await ac.post("/scim/v2/Users", json=payload, headers=AUTH_HEADER)
            assert first.status_code == 201
            res = await ac.post("/scim/v2/Users", json=payload, headers=AUTH_HEADER)
        assert res.status_code == 409
        assert res.headers["content-type"].startswith("application/scim+json")
        body = res.json()
        assert body["status"] == "409"
        assert body["scimType"] == "uniqueness"

    async def test_missing_user_is_not_found(self, db_session):
        app = _build_app(db_session)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get(f"/scim/v2/Users/{uuid.uuid4()}", headers=AUTH_HEADER)
        assert res.status_code == 404
        body = res.json()
        assert body["status"] == "404"
        assert body["scimType"] == "notFound"
