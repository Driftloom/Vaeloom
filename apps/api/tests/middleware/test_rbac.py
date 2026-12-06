import pytest
from fastapi import FastAPI, Depends
from httpx import AsyncClient, ASGITransport

from api.dependencies import get_membership_roles
from api.middleware.rbac import (
    require_role,
    require_permission,
    ROLE_HIERARCHY,
    ROLE_PERMISSIONS,
)


class TestRBACConfig:
    def test_role_hierarchy_order(self):
        assert ROLE_HIERARCHY["viewer"] < ROLE_HIERARCHY["editor"]
        assert ROLE_HIERARCHY["editor"] < ROLE_HIERARCHY["admin"]
        assert ROLE_HIERARCHY["admin"] < ROLE_HIERARCHY["owner"]

    def test_viewer_permissions(self):
        perms = ROLE_PERMISSIONS["viewer"]
        assert "workspace:read" in perms
        assert "workspace:write" not in perms

    def test_editor_permissions(self):
        perms = ROLE_PERMISSIONS["editor"]
        assert "workspace:read" in perms
        assert "workspace:write" in perms
        assert "workspace:delete" not in perms

    def test_admin_permissions(self):
        perms = ROLE_PERMISSIONS["admin"]
        assert "workspace:read" in perms
        assert "workspace:write" in perms
        assert "workspace:delete" in perms
        assert "workspace:manage_members" in perms
        assert "workspace:manage_billing" in perms


def _override_identity(app: FastAPI, user: dict | None, roles: list[str] | None):
    """Override the authenticated user and the per-request membership lookup.

    The token payload deliberately carries no ``roles`` claim: authorization
    must come from the overridden membership resolver (D-061).
    """
    from api.dependencies import get_current_user

    async def fake_current_user():
        return user

    async def fake_membership_roles():
        return roles or []

    app.dependency_overrides[get_current_user] = fake_current_user
    app.dependency_overrides[get_membership_roles] = fake_membership_roles


@pytest.mark.asyncio
class TestRequireRole:
    def _build_app(self, user_roles: list[str] | None = None):
        app = FastAPI()
        _override_identity(
            app,
            None if user_roles is None else {"sub": "user-1", "email": "test@test.com"},
            user_roles,
        )

        @app.get("/admin")
        async def admin_endpoint(_=Depends(require_role("admin"))):
            return {"ok": True}

        @app.get("/editor")
        async def editor_endpoint(_=Depends(require_role("editor"))):
            return {"ok": True}

        @app.get("/viewer")
        async def viewer_endpoint(_=Depends(require_role("viewer"))):
            return {"ok": True}

        return app

    async def test_admin_can_access_admin_route(self):
        app = self._build_app(user_roles=["admin"])
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/admin")
            assert res.status_code == 200

    async def test_owner_can_access_admin_route(self):
        app = self._build_app(user_roles=["owner"])
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/admin")
            assert res.status_code == 200

    async def test_admin_can_access_editor_route(self):
        app = self._build_app(user_roles=["admin"])
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/editor")
            assert res.status_code == 200

    async def test_editor_cannot_access_admin_route(self):
        app = self._build_app(user_roles=["editor"])
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/admin")
            assert res.status_code == 403
            assert "Requires role: admin" in res.json()["detail"]

    async def test_member_cannot_access_editor_route(self):
        app = self._build_app(user_roles=["member"])
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/editor")
            assert res.status_code == 403

    async def test_viewer_cannot_access_editor_route(self):
        app = self._build_app(user_roles=["viewer"])
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/editor")
            assert res.status_code == 403
            assert "Requires role: editor" in res.json()["detail"]

    async def test_unauthenticated_returns_401(self):
        app = self._build_app(user_roles=None)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/viewer")
            assert res.status_code == 401
            assert "Not authenticated" in res.json()["detail"]

    async def test_token_realm_access_roles_are_ignored(self):
        """A realm_access claim must not substitute for membership (D-061)."""
        app = FastAPI()
        _override_identity(
            app,
            {"sub": "user-1", "email": "test@test.com", "realm_access": {"roles": ["admin"]}},
            [],
        )

        @app.get("/admin")
        async def admin_endpoint(_=Depends(require_role("admin"))):
            return {"ok": True}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/admin")
            assert res.status_code == 403


@pytest.mark.asyncio
class TestRequirePermission:
    def _build_app(self, user_roles: list[str] | None = None):
        app = FastAPI()
        _override_identity(
            app,
            None if user_roles is None else {"sub": "user-1", "email": "test@test.com"},
            user_roles,
        )

        @app.get("/read")
        async def read_endpoint(_=Depends(require_permission("workspace:read"))):
            return {"ok": True}

        @app.get("/delete")
        async def delete_endpoint(_=Depends(require_permission("workspace:delete"))):
            return {"ok": True}

        @app.get("/billing")
        async def billing_endpoint(_=Depends(require_permission("workspace:manage_billing"))):
            return {"ok": True}

        return app

    async def test_admin_has_all_permissions(self):
        app = self._build_app(user_roles=["admin"])
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            assert (await ac.get("/read")).status_code == 200
            assert (await ac.get("/delete")).status_code == 200
            assert (await ac.get("/billing")).status_code == 200

    async def test_viewer_only_read_permission(self):
        app = self._build_app(user_roles=["viewer"])
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            assert (await ac.get("/read")).status_code == 200
            assert (await ac.get("/delete")).status_code == 403
            assert (await ac.get("/billing")).status_code == 403

    async def test_editor_read_write_no_delete(self):
        app = self._build_app(user_roles=["editor"])
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            assert (await ac.get("/read")).status_code == 200
            assert (await ac.get("/delete")).status_code == 403
            assert (await ac.get("/billing")).status_code == 403

    async def test_unauthenticated_returns_401(self):
        app = self._build_app(user_roles=None)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/read")
            assert res.status_code == 401

    async def test_no_matching_permission(self):
        app = self._build_app(user_roles=["editor"])

        @app.get("/unknown")
        async def unknown_endpoint(_=Depends(require_permission("workspace:nonexistent"))):
            return {"ok": True}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/unknown")
            assert res.status_code == 403
            assert "Requires permission" in res.json()["detail"]

    async def test_unknown_role_has_no_permissions(self):
        app = self._build_app(user_roles=["superuser"])
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/read")
            assert res.status_code == 403
