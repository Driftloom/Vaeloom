"""D-061: authorization roles come from membership, never from the token.

The defect this pins: ``dependencies.require_role`` read ``roles`` /
``realm_access.roles`` off the JWT payload, while ``auth_service._create_jwt``
never emits either claim. Every real user therefore got 403 on every
``require_role("admin")`` route, and a hand-minted token carrying
``roles: ["admin"]`` passed with no membership at all.

The contract now:

* the role is resolved per request from ``workspace_users`` (plus workspace
  ownership, which signup creates without a membership row);
* the stored value is normalised case-insensitively (``ADMIN`` == ``admin``);
* memberships are scoped to the caller's tenant, so the buggy cross-tenant
  invite cannot confer a role;
* ``roles`` / ``realm_access.roles`` in the token are ignored.

Every negative control asserts the exact 403, not ``in (401, 403)``.
"""

import uuid

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from api.database import get_db
from api.dependencies import get_current_user
from api.models.schema import Tenant, User, Workspace, WorkspaceUser
from api.routers.admin_console import router as admin_router


def _app(db_session, user_payload: dict) -> FastAPI:
    app = FastAPI()
    app.include_router(admin_router)

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: user_payload
    return app


async def _tenant(db_session, label: str) -> Tenant:
    tenant = Tenant(name=label, slug=f"{label}-{uuid.uuid4().hex[:6]}", status="ACTIVE")
    db_session.add(tenant)
    await db_session.flush()
    return tenant


async def _user(db_session, tenant: Tenant, label: str) -> User:
    user = User(
        email=f"{label}-{uuid.uuid4().hex[:8]}@test.com",
        display_name=label,
        tenant_id=tenant.id,
        status="ACTIVE",
    )
    db_session.add(user)
    await db_session.flush()
    return user


async def _workspace(db_session, owner: User) -> Workspace:
    workspace = Workspace(user_id=owner.id, name=f"{owner.display_name}'s Workspace")
    db_session.add(workspace)
    await db_session.flush()
    return workspace


async def _member(db_session, workspace: Workspace, user: User, role: str) -> WorkspaceUser:
    membership = WorkspaceUser(workspace_id=workspace.id, user_id=user.id, role=role)
    db_session.add(membership)
    await db_session.flush()
    return membership


async def _get(app: FastAPI, path: str):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        return await ac.get(path)


class TestAdminConsoleReachability:
    """The A8 acceptance proof: admin 200, member 403, on the real router."""

    async def test_admin_membership_reaches_admin_tenants(self, db_session):
        tenant = await _tenant(db_session, "Acme")
        admin = await _user(db_session, tenant, "admin")
        workspace = await _workspace(db_session, admin)
        # Deliberately legacy casing: the read path must normalise it.
        await _member(db_session, workspace, admin, "ADMIN")

        app = _app(
            db_session,
            {"sub": str(admin.id), "tenant_id": str(tenant.id), "roles": []},
        )
        res = await _get(app, f"/admin/tenants/{tenant.id}/status")

        assert res.status_code == 200

    async def test_plain_member_is_denied(self, db_session):
        tenant = await _tenant(db_session, "Acme")
        admin = await _user(db_session, tenant, "admin")
        workspace = await _workspace(db_session, admin)
        member = await _user(db_session, tenant, "member")
        await _member(db_session, workspace, member, "MEMBER")

        app = _app(
            db_session,
            {"sub": str(member.id), "tenant_id": str(tenant.id), "roles": []},
        )
        res = await _get(app, f"/admin/tenants/{tenant.id}/status")

        assert res.status_code == 403

    async def test_token_roles_claim_does_not_grant_access(self, db_session):
        """A signed token saying ``roles: ["admin"]`` is not a membership."""
        tenant = await _tenant(db_session, "Acme")
        outsider = await _user(db_session, tenant, "outsider")

        app = _app(
            db_session,
            {
                "sub": str(outsider.id),
                "tenant_id": str(tenant.id),
                "roles": ["admin"],
                "realm_access": {"roles": ["admin"]},
            },
        )
        res = await _get(app, f"/admin/tenants/{tenant.id}/status")

        assert res.status_code == 403

    async def test_cross_tenant_membership_does_not_grant_access(self, db_session):
        tenant_a = await _tenant(db_session, "TenantA")
        tenant_b = await _tenant(db_session, "TenantB")
        admin_a = await _user(db_session, tenant_a, "admin-a")
        workspace = await _workspace(db_session, admin_a)
        intruder = await _user(db_session, tenant_b, "intruder")
        await _member(db_session, workspace, intruder, "ADMIN")

        app = _app(
            db_session,
            {"sub": str(intruder.id), "tenant_id": str(tenant_b.id), "roles": []},
        )
        res = await _get(app, f"/admin/tenants/{tenant_a.id}/status")

        assert res.status_code == 403

    async def test_workspace_owner_needs_no_membership_row(self, db_session):
        """Signup creates a workspace but no ``workspace_users`` row."""
        tenant = await _tenant(db_session, "Acme")
        owner = await _user(db_session, tenant, "owner")
        await _workspace(db_session, owner)

        app = _app(
            db_session,
            {"sub": str(owner.id), "tenant_id": str(tenant.id), "roles": []},
        )
        res = await _get(app, f"/admin/tenants/{tenant.id}/status")

        assert res.status_code == 200


class TestRoleNormalisation:
    def test_known_roles_are_lowercased(self):
        from api.roles import normalize_role

        assert normalize_role("ADMIN") == "admin"
        assert normalize_role("Owner") == "owner"
        assert normalize_role(" Member ") == "member"
        assert normalize_role("VIEWER") == "viewer"

    def test_unknown_role_has_no_privilege(self):
        from api.roles import role_level

        assert role_level("superuser") == 0
        assert role_level(None) == 0

    def test_hierarchy_is_ordered(self):
        from api.roles import role_level

        assert role_level("viewer") < role_level("member") < role_level("admin") < role_level("owner")
