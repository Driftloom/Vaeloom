"""A4 — tenant status gate.

A suspended tenant must stop serving traffic on every path:

* ``login`` — no new session;
* ``refresh`` — a token minted before the suspension cannot be exchanged;
* any authenticated request — an access token minted before the suspension
  stops working immediately.

Suspension and restoration are admin actions and both write an audit event.

The tests use the real middleware stack (the shared ``client`` fixture mounts
``AuthMiddleware`` and ``TenantMiddleware``), so the "existing access token is
refused" case exercises the middleware rather than a simulated stand-in.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text

from api.models.schema import Tenant, User

PASSWORD = "StrongPassword123!"


async def _signup(client: AsyncClient, email: str) -> dict:
    res = await client.post(
        "/api/v1/auth/signup",
        json={"email": email, "password": PASSWORD, "display_name": "Status User"},
    )
    assert res.status_code == 201, res.text
    return res.json()


async def _tenant_for(db_session, email: str) -> Tenant:
    user = (
        await db_session.execute(select(User).where(User.email == email))
    ).scalar_one()
    assert user.tenant_id is not None, "signup must provision a tenant"
    tenant = await db_session.get(Tenant, user.tenant_id)
    assert tenant is not None
    return tenant


async def _set_status(db_session, tenant: Tenant, status: str) -> None:
    tenant.status = status
    await db_session.commit()


class TestSuspendedTenant:
    async def test_login_is_refused(self, client: AsyncClient, db_session):
        email = "status-login@vaeloom.test"
        await _signup(client, email)
        tenant = await _tenant_for(db_session, email)
        await _set_status(db_session, tenant, "SUSPENDED")

        res = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
        )
        assert res.status_code == 403, res.text
        assert res.json()["error"]["code"] == "tenant_suspended"

    async def test_refresh_is_refused(self, client: AsyncClient, db_session):
        email = "status-refresh@vaeloom.test"
        signup = await _signup(client, email)
        tenant = await _tenant_for(db_session, email)
        await _set_status(db_session, tenant, "SUSPENDED")

        res = await client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": signup["refresh_token"]},
        )
        assert res.status_code == 403, res.text
        assert res.json()["error"]["code"] == "tenant_suspended"

    async def test_existing_access_token_is_refused(self, client: AsyncClient, db_session):
        email = "status-token@vaeloom.test"
        signup = await _signup(client, email)
        tenant = await _tenant_for(db_session, email)

        # The token works before the suspension — otherwise this test would
        # pass for the wrong reason.
        ok = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {signup['access_token']}"},
        )
        assert ok.status_code == 200, ok.text

        await _set_status(db_session, tenant, "SUSPENDED")

        res = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {signup['access_token']}"},
        )
        assert res.status_code == 403, res.text
        body = res.json()
        assert body["error"]["code"] == "tenant_suspended"
        assert body["error"]["details"]["tenant_id"] == str(tenant.id)

    async def test_workspace_routes_are_refused_too(self, client: AsyncClient, db_session):
        """The gate is not limited to /auth/me."""
        email = "status-workspace@vaeloom.test"
        signup = await _signup(client, email)
        tenant = await _tenant_for(db_session, email)
        await _set_status(db_session, tenant, "SUSPENDED")

        res = await client.get(
            "/api/v1/workspaces",
            headers={"Authorization": f"Bearer {signup['access_token']}"},
        )
        assert res.status_code == 403, res.text
        assert res.json()["error"]["code"] == "tenant_suspended"

    async def test_restored_tenant_can_log_in_again(self, client: AsyncClient, db_session):
        email = "status-restore@vaeloom.test"
        await _signup(client, email)
        tenant = await _tenant_for(db_session, email)

        await _set_status(db_session, tenant, "SUSPENDED")
        blocked = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
        )
        assert blocked.status_code == 403

        await _set_status(db_session, tenant, "ACTIVE")
        res = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
        )
        assert res.status_code == 200, res.text
        assert res.json()["access_token"]


class TestAdminLifecycle:
    async def test_suspend_and_restore_are_audited(self, client: AsyncClient, db_session):
        from api.services.tenant_status import set_tenant_status

        email = "status-admin@vaeloom.test"
        await _signup(client, email)
        tenant = await _tenant_for(db_session, email)

        await set_tenant_status(
            db_session, tenant.id, "SUSPENDED", actor_id="admin-1", reason="billing"
        )
        await db_session.commit()

        await set_tenant_status(
            db_session, tenant.id, "ACTIVE", actor_id="admin-1", reason="paid"
        )
        await db_session.commit()

        rows = (
            await db_session.execute(
                text(
                    "SELECT action, metadata FROM audit_events "
                    "WHERE action IN ('tenant_suspended', 'tenant_restored') "
                    "AND resource_id = :tid ORDER BY created_at"
                ),
                {"tid": str(tenant.id)},
            )
        ).all()
        assert [row[0] for row in rows] == ["tenant_suspended", "tenant_restored"]
        assert "billing" in rows[0][1]
        assert "paid" in rows[1][1]

    async def test_admin_endpoint_suspends_then_restores(self, client: AsyncClient, db_session):
        email = "status-endpoint@vaeloom.test"
        signup = await _signup(client, email)
        tenant = await _tenant_for(db_session, email)
        headers = {"Authorization": f"Bearer {signup['access_token']}"}

        suspended = await client.post(
            f"/admin/tenants/{tenant.id}/suspend",
            json={"reason": "policy review"},
            headers=headers,
        )
        assert suspended.status_code == 200, suspended.text
        assert suspended.json()["status"] == "SUSPENDED"

        blocked = await client.get("/api/v1/auth/me", headers=headers)
        assert blocked.status_code == 403
        assert blocked.json()["error"]["code"] == "tenant_suspended"

        restored = await client.post(
            f"/admin/tenants/{tenant.id}/restore",
            json={"reason": "cleared"},
            headers=headers,
        )
        assert restored.status_code == 200, restored.text
        assert restored.json()["status"] == "ACTIVE"

        allowed = await client.get("/api/v1/auth/me", headers=headers)
        assert allowed.status_code == 200, allowed.text

    async def test_non_admin_cannot_suspend(self, client: AsyncClient, db_session):
        """Negative control: the lifecycle endpoints are admin-only."""
        from api.models.schema import Workspace, WorkspaceUser

        email = "status-nonadmin@vaeloom.test"
        signup = await _signup(client, email)
        tenant = await _tenant_for(db_session, email)
        caller = (
            await db_session.execute(select(User).where(User.email == email))
        ).scalar_one()

        # Demote the caller: hand workspace ownership to another account in
        # the same tenant and leave the caller with a plain member membership.
        # The role is resolved per request (D-061), so the token is unchanged.
        owner = User(
            email="status-owner@vaeloom.test",
            display_name="Owner",
            tenant_id=tenant.id,
            status="ACTIVE",
        )
        db_session.add(owner)
        await db_session.flush()
        workspace = (
            await db_session.execute(
                select(Workspace).where(Workspace.user_id == caller.id)
            )
        ).scalar_one()
        workspace.user_id = owner.id
        existing_membership = (
            await db_session.execute(
                select(WorkspaceUser).where(
                    WorkspaceUser.workspace_id == workspace.id,
                    WorkspaceUser.user_id == caller.id,
                )
            )
        ).scalar_one_or_none()
        if existing_membership is not None:
            existing_membership.role = "member"
        else:
            db_session.add(
                WorkspaceUser(
                    workspace_id=workspace.id, user_id=caller.id, role="member"
                )
            )
        await db_session.commit()

        res = await client.post(
            f"/admin/tenants/{tenant.id}/suspend",
            json={"reason": "nope"},
            headers={"Authorization": f"Bearer {signup['access_token']}"},
        )
        assert res.status_code == 403, res.text

        # And the tenant was not suspended.
        db_session.expunge_all()
        tenant_after = await db_session.get(Tenant, tenant.id)
        assert tenant_after.status == "ACTIVE"


class TestStatusResolution:
    async def test_unknown_tenant_is_not_active(self, db_session):
        from api.services.tenant_status import is_tenant_active

        assert await is_tenant_active(db_session, None) is True
        assert (
            await is_tenant_active(
                db_session, "00000000-0000-0000-0000-000000000000"
            )
            is False
        )

    async def test_suspended_status_is_refused_by_the_service(self, db_session):
        from api.errors import ApiError
        from api.services.tenant_status import assert_tenant_active

        email = "status-service@vaeloom.test"
        tenant = Tenant(
            name="Service Tenant",
            slug="service-tenant",
            domain="service.test",
            kind="organization",
            status="SUSPENDED",
            plan="enterprise",
        )
        db_session.add(tenant)
        await db_session.commit()

        with pytest.raises(ApiError) as excinfo:
            await assert_tenant_active(db_session, tenant.id, reason="test")
        assert excinfo.value.code == "tenant_suspended"
        assert excinfo.value.status_code == 403
        assert excinfo.value.details["status"] == "SUSPENDED"
