"""A1 personal tenant provisioning and A2 tenant-scoped invitations.

Every assertion here is about behaviour that used to be faked:

* signup reused one shared ``default`` tenant and created no membership row;
* ``POST /workspaces/{id}/invites`` inserted a ``WorkspaceUser`` row for any
  account with a matching email, across tenants, swallowed every exception and
  returned ``201 {"status": "invited"}`` without recording anything.

Status codes are pinned exactly. Invitation acceptance uses 400 for unknown,
expired, consumed, revoked and declined tokens; 403 for an address or tenant
mismatch; 404 only when a workspace/invitation id cannot be resolved.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text

from api.models.schema import Tenant, User, WorkspaceInvitation, WorkspaceUser


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _signup(
    client: AsyncClient,
    email: str,
    password: str = "StrongPass123!",
    invitation_token: str | None = None,
) -> dict:
    payload: dict = {"email": email, "password": password}
    if invitation_token is not None:
        payload["invitation_token"] = invitation_token
    res = await client.post("/api/v1/auth/signup", json=payload)
    assert res.status_code == 201, res.text
    return res.json()


async def _me(client: AsyncClient, token: str) -> dict:
    res = await client.get("/api/v1/auth/me", headers=_bearer(token))
    assert res.status_code == 200, res.text
    return res.json()


async def _workspaces(client: AsyncClient, token: str) -> list[dict]:
    res = await client.get("/api/v1/workspaces", headers=_bearer(token))
    assert res.status_code == 200, res.text
    return res.json()


async def _create_workspace(client: AsyncClient, token: str, name: str) -> dict:
    res = await client.post(
        "/api/v1/workspaces", json={"name": name}, headers=_bearer(token)
    )
    assert res.status_code == 201, res.text
    return res.json()


async def _invite(
    client: AsyncClient,
    token: str,
    workspace_id: str,
    email: str,
    role: str = "member",
):
    return await client.post(
        f"/api/v1/workspaces/{workspace_id}/invitations",
        json={"email": email, "role": role},
        headers=_bearer(token),
    )


@pytest.fixture
def sent_emails(monkeypatch) -> list[dict]:
    """Capture invitation emails instead of touching a provider."""
    captured: list[dict] = []

    async def fake_send(
        to_email: str,
        workspace_name: str,
        inviter_name: str,
        invite_url: str,
        role: str = "member",
        expires_days: int = 7,
    ) -> dict:
        captured.append(
            {
                "to_email": to_email,
                "workspace_name": workspace_name,
                "inviter_name": inviter_name,
                "invite_url": invite_url,
                "role": role,
                "expires_days": expires_days,
            }
        )
        return {"success": True, "simulated": False}

    from api.services.email_service import email_service

    monkeypatch.setattr(email_service, "send_workspace_invitation", fake_send)
    return captured


def _raw_token(email: dict) -> str:
    return email["invite_url"].rsplit("/", 1)[-1]


async def _load_invitation(db_session, invitation_id: str) -> WorkspaceInvitation:
    db_session.expire_all()
    return (
        await db_session.execute(
            select(WorkspaceInvitation).where(
                WorkspaceInvitation.id == uuid.UUID(invitation_id)
            )
        )
    ).scalar_one()


class TestPersonalTenantProvisioning:
    async def test_two_signups_get_distinct_personal_tenants(self, client, db_session):
        alice = await _signup(client, "alice@alpha.test")
        bob = await _signup(client, "bob@beta.test")

        alice_me = await _me(client, alice["access_token"])
        bob_me = await _me(client, bob["access_token"])

        assert alice_me["tenant_id"] != bob_me["tenant_id"]
        assert alice_me["tenant_kind"] == "personal"
        assert bob_me["tenant_kind"] == "personal"
        assert alice_me["tenant_slug"].startswith("alpha-")
        assert bob_me["tenant_slug"].startswith("beta-")

        alice_workspaces = await _workspaces(client, alice["access_token"])
        bob_workspaces = await _workspaces(client, bob["access_token"])
        assert len(alice_workspaces) == 1
        assert len(bob_workspaces) == 1
        assert alice_workspaces[0]["id"] != bob_workspaces[0]["id"]

        db_session.expire_all()
        stored = (
            await db_session.execute(
                select(User).where(User.email == "alice@alpha.test")
            )
        ).scalar_one()
        assert str(stored.tenant_id) == alice_me["tenant_id"]

        owner_rows = (
            await db_session.execute(
                select(WorkspaceUser).where(
                    WorkspaceUser.workspace_id == uuid.UUID(alice_workspaces[0]["id"])
                )
            )
        ).scalars().all()
        assert len(owner_rows) == 1
        assert owner_rows[0].role == "owner"

    async def test_signup_does_not_reuse_the_legacy_default_tenant(
        self, client, db_session
    ):
        signed = await _signup(client, "solo@gamma.test")
        me = await _me(client, signed["access_token"])

        db_session.expire_all()
        tenant = await db_session.get(Tenant, uuid.UUID(me["tenant_id"]))
        assert tenant is not None
        assert tenant.slug != "default"
        assert tenant.kind == "personal"


class TestInvitationCreation:
    async def test_owner_invites_and_token_is_hashed(
        self, client, db_session, sent_emails
    ):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]

        res = await _invite(
            client, owner["access_token"], workspace["id"], "newhire@acme.test", "editor"
        )

        assert res.status_code == 202
        body = res.json()
        assert body["status"] == "recorded"
        assert body["delivery"] == "sent"
        assert body["email"] == "newhire@acme.test"
        assert body["role"] == "editor"
        assert body["workspace_id"] == workspace["id"]

        assert len(sent_emails) == 1
        raw = _raw_token(sent_emails[0])
        assert sent_emails[0]["to_email"] == "newhire@acme.test"
        assert sent_emails[0]["role"] == "editor"

        invitation = await _load_invitation(db_session, body["invitation_id"])
        assert invitation.status == "pending"
        assert invitation.token_hash == hashlib.sha256(raw.encode("utf-8")).hexdigest()
        assert raw != invitation.token_hash
        assert invitation.email == "newhire@acme.test"

    async def test_unknown_email_gets_the_same_202_and_a_record(
        self, client, db_session, sent_emails
    ):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]

        known = await _invite(
            client, owner["access_token"], workspace["id"], "someone@else.test"
        )
        missing = await _invite(
            client, owner["access_token"], workspace["id"], "nobody@else.test"
        )

        assert known.status_code == 202
        assert missing.status_code == 202
        assert set(known.json()) == set(missing.json())
        assert known.json()["status"] == missing.json()["status"] == "recorded"

        rows = (
            await db_session.execute(
                select(WorkspaceInvitation).where(
                    WorkspaceInvitation.workspace_id == uuid.UUID(workspace["id"])
                )
            )
        ).scalars().all()
        assert {row.email for row in rows} == {"someone@else.test", "nobody@else.test"}

    async def test_duplicate_pending_invitation_is_409(
        self, client, sent_emails
    ):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]

        first = await _invite(
            client, owner["access_token"], workspace["id"], "dup@acme.test"
        )
        second = await _invite(
            client, owner["access_token"], workspace["id"], "dup@acme.test"
        )

        assert first.status_code == 202
        assert second.status_code == 409
        assert second.json()["error"]["code"] == "invitation_already_pending"

    async def test_invite_requires_workspace_admin(self, client, sent_emails):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]

        created = await _invite(
            client, owner["access_token"], workspace["id"], "member@acme.test", "member"
        )
        raw = _raw_token(sent_emails[-1])
        member = await _signup(client, "member@acme.test", invitation_token=raw)

        res = await _invite(
            client, member["access_token"], workspace["id"], "third@acme.test"
        )
        assert res.status_code == 403

    async def test_admin_of_one_workspace_cannot_invite_into_another(
        self, client, sent_emails
    ):
        """Negative control for D-061: a role held in workspace A is not a role
        in workspace B, even inside one tenant."""
        owner = await _signup(client, "owner@acme.test")
        first = (await _workspaces(client, owner["access_token"]))[0]
        second = await _create_workspace(client, owner["access_token"], "Second")

        await _invite(
            client, owner["access_token"], first["id"], "delegate@acme.test", "admin"
        )
        delegate = await _signup(
            client, "delegate@acme.test", invitation_token=_raw_token(sent_emails[-1])
        )

        allowed = await _invite(
            client, delegate["access_token"], first["id"], "ok@acme.test"
        )
        assert allowed.status_code == 202

        denied = await _invite(
            client, delegate["access_token"], second["id"], "nope@acme.test"
        )
        assert denied.status_code == 403

    async def test_foreign_workspace_is_403(self, client, sent_emails):
        """A foreign workspace cannot be invited into.

        The status is 403, not the 404 this endpoint used to answer. The
        workspace-access denial family (audit decision D2) is 401
        unauthenticated, 403 authenticated-but-not-permitted (including
        cross-tenant), 404 resource-not-found, 503
        dependency-unavailable. The old ``require_workspace_role``
        answered 404 for a workspace in another tenant, which also made
        it indistinguishable from a workspace that does not exist.

        That was deliberate at the time -- a 404 is not a cross-tenant
        existence oracle -- and D2 trades it for one consistent answer.
        The trade-off is recorded as F-7 in the audit artifact so it can
        be revisited deliberately rather than inherited by accident.

        What this test pins is the security property: the invitation is
        refused, and it is refused for a workspace the caller does not
        control.
        """
        alice = await _signup(client, "alice@alpha.test")
        bob = await _signup(client, "bob@beta.test")
        bob_workspace = (await _workspaces(client, bob["access_token"]))[0]

        res = await _invite(
            client, alice["access_token"], bob_workspace["id"], "x@alpha.test"
        )
        assert res.status_code == 403

    async def test_owner_role_is_not_invitable(self, client, sent_emails):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]

        res = await _invite(
            client, owner["access_token"], workspace["id"], "x@acme.test", "owner"
        )
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "invalid_role"

    async def test_delivery_failure_is_202_pending(self, client, monkeypatch):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]

        async def fail(**_kwargs):
            return {"success": False}

        from api.services.email_service import email_service

        monkeypatch.setattr(email_service, "send_workspace_invitation", fail)

        res = await _invite(
            client, owner["access_token"], workspace["id"], "late@acme.test"
        )
        assert res.status_code == 202
        assert res.json()["status"] == "recorded"
        assert res.json()["delivery"] == "pending"

    async def test_simulated_delivery_is_pending_not_sent(
        self, client, monkeypatch
    ):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]

        async def simulated(**_kwargs):
            return {"success": True, "simulated": True}

        from api.services.email_service import email_service

        monkeypatch.setattr(email_service, "send_workspace_invitation", simulated)

        res = await _invite(
            client, owner["access_token"], workspace["id"], "sim@acme.test"
        )
        assert res.status_code == 202
        assert res.json()["delivery"] == "pending"


class TestInvitedSignup:
    async def test_invited_signup_joins_inviter_tenant_and_workspace(
        self, client, db_session, sent_emails
    ):
        owner = await _signup(client, "owner@acme.test")
        owner_me = await _me(client, owner["access_token"])
        workspace = (await _workspaces(client, owner["access_token"]))[0]

        await _invite(
            client, owner["access_token"], workspace["id"], "newhire@acme.test", "editor"
        )
        raw = _raw_token(sent_emails[-1])

        joined = await _signup(client, "newhire@acme.test", invitation_token=raw)
        joined_me = await _me(client, joined["access_token"])

        assert joined_me["tenant_id"] == owner_me["tenant_id"]
        assert joined_me["tenant_kind"] == "personal"

        joined_workspaces = await _workspaces(client, joined["access_token"])
        assert [ws["id"] for ws in joined_workspaces] == [workspace["id"]]

        invitation = (
            await db_session.execute(
                select(WorkspaceInvitation).where(
                    WorkspaceInvitation.workspace_id == uuid.UUID(workspace["id"])
                )
            )
        ).scalars().one()
        assert invitation.status == "accepted"
        assert invitation.accepted_at is not None

        db_session.expire_all()
        memberships = (
            await db_session.execute(
                select(WorkspaceUser).where(
                    WorkspaceUser.workspace_id == uuid.UUID(workspace["id"])
                )
            )
        ).scalars().all()
        assert len(memberships) == 2
        roles = {row.user_id: row.role for row in memberships}
        assert sorted(roles.values()) == ["editor", "owner"]

    async def test_invited_signup_records_the_workspace_onboarding_step(
        self, client, sent_emails
    ):
        """An invited member has a workspace, so the step is complete.

        The invitation path creates the onboarding state already pointing at
        the invited workspace. The service used to record the workspace step
        only when the state pointed somewhere *else*, so exactly the users
        the invitation was made for were the ones whose workspace step stayed
        incomplete.
        """
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]

        await _invite(
            client, owner["access_token"], workspace["id"], "newhire@acme.test", "member"
        )
        raw = _raw_token(sent_emails[-1])

        joined = await _signup(client, "newhire@acme.test", invitation_token=raw)

        res = await client.get(
            "/api/v1/onboarding", headers=_bearer(joined["access_token"])
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["workspace_id"] == workspace["id"]
        assert "WORKSPACE" in body["completed_steps"]
        assert body["current_step"] == "RESUME"

    async def test_invited_signup_cannot_see_the_inviters_other_workspaces(
        self, client, sent_emails
    ):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]
        secret = await _create_workspace(client, owner["access_token"], "Secret")

        await _invite(
            client, owner["access_token"], workspace["id"], "newhire@acme.test"
        )
        joined = await _signup(
            client, "newhire@acme.test", invitation_token=_raw_token(sent_emails[-1])
        )

        joined_workspaces = await _workspaces(client, joined["access_token"])
        ids = {ws["id"] for ws in joined_workspaces}
        assert ids == {workspace["id"]}
        assert secret["id"] not in ids

    async def test_invalid_token_signup_is_400(self, client):
        res = await client.post(
            "/api/v1/auth/signup",
            json={
                "email": "nobody@acme.test",
                "password": "StrongPass123!",
                "invitation_token": "not-a-real-token",
            },
        )
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "invitation_invalid"

    async def test_expired_token_signup_is_400(
        self, client, db_session, sent_emails
    ):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]
        created = await _invite(
            client, owner["access_token"], workspace["id"], "late@acme.test"
        )
        invitation = await _load_invitation(db_session, created.json()["invitation_id"])
        invitation.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        await db_session.commit()

        res = await client.post(
            "/api/v1/auth/signup",
            json={
                "email": "late@acme.test",
                "password": "StrongPass123!",
                "invitation_token": _raw_token(sent_emails[-1]),
            },
        )
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "invitation_invalid"

    async def test_email_mismatch_signup_is_403(
        self, client, sent_emails
    ):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]
        await _invite(
            client, owner["access_token"], workspace["id"], "intended@acme.test"
        )

        res = await client.post(
            "/api/v1/auth/signup",
            json={
                "email": "impostor@acme.test",
                "password": "StrongPass123!",
                "invitation_token": _raw_token(sent_emails[-1]),
            },
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "invitation_email_mismatch"


class TestInvitationAcceptance:
    async def _tenant_with_two_workspaces(self, client, sent_emails):
        owner = await _signup(client, "owner@acme.test")
        first = (await _workspaces(client, owner["access_token"]))[0]
        second = await _create_workspace(client, owner["access_token"], "Second")

        await _invite(
            client, owner["access_token"], first["id"], "member@acme.test", "editor"
        )
        member = await _signup(
            client, "member@acme.test", invitation_token=_raw_token(sent_emails[-1])
        )
        return owner, member, first, second

    async def test_same_tenant_member_accepts_a_second_workspace(
        self, client, db_session, sent_emails
    ):
        owner, member, _first, second = await self._tenant_with_two_workspaces(
            client, sent_emails
        )

        created = await _invite(
            client, owner["access_token"], second["id"], "member@acme.test", "viewer"
        )
        assert created.status_code == 202

        res = await client.post(
            f"/api/v1/workspaces/invitations/{_raw_token(sent_emails[-1])}/accept",
            headers=_bearer(member["access_token"]),
        )
        assert res.status_code == 200
        assert res.json()["status"] == "accepted"
        assert res.json()["workspace_id"] == second["id"]
        assert res.json()["role"] == "viewer"

        db_session.expire_all()
        membership = (
            await db_session.execute(
                select(WorkspaceUser).where(
                    WorkspaceUser.workspace_id == uuid.UUID(second["id"]),
                    WorkspaceUser.user_id
                    == uuid.UUID(
                        (await _me(client, member["access_token"]))["user"]["id"]
                    ),
                )
            )
        ).scalar_one()
        assert membership.role == "viewer"

        replay = await client.post(
            f"/api/v1/workspaces/invitations/{_raw_token(sent_emails[-1])}/accept",
            headers=_bearer(member["access_token"]),
        )
        assert replay.status_code == 400
        assert replay.json()["error"]["code"] == "invitation_invalid"

    async def test_cross_tenant_acceptance_is_403_and_creates_no_membership(
        self, client, db_session, sent_emails
    ):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]
        await _invite(
            client, owner["access_token"], workspace["id"], "outsider@other.test"
        )
        outsider = await _signup(client, "outsider@other.test")

        res = await client.post(
            f"/api/v1/workspaces/invitations/{_raw_token(sent_emails[-1])}/accept",
            headers=_bearer(outsider["access_token"]),
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "invitation_tenant_mismatch"

        db_session.expire_all()
        rows = (
            await db_session.execute(
                select(WorkspaceUser).where(
                    WorkspaceUser.workspace_id == uuid.UUID(workspace["id"])
                )
            )
        ).scalars().all()
        assert len(rows) == 1  # the owner only

    async def test_decline_marks_the_row_and_creates_no_membership(
        self, client, db_session, sent_emails
    ):
        owner, member, _first, second = await self._tenant_with_two_workspaces(
            client, sent_emails
        )
        await _invite(
            client, owner["access_token"], second["id"], "member@acme.test"
        )
        raw = _raw_token(sent_emails[-1])

        res = await client.post(
            f"/api/v1/workspaces/invitations/{raw}/decline",
            headers=_bearer(member["access_token"]),
        )
        assert res.status_code == 200
        assert res.json()["status"] == "declined"

        db_session.expire_all()
        invitation = (
            await db_session.execute(
                select(WorkspaceInvitation).where(
                    WorkspaceInvitation.workspace_id == uuid.UUID(second["id"])
                )
            )
        ).scalar_one()
        assert invitation.status == "declined"
        assert invitation.accepted_at is None

        rows = (
            await db_session.execute(
                select(WorkspaceUser).where(
                    WorkspaceUser.workspace_id == uuid.UUID(second["id"])
                )
            )
        ).scalars().all()
        assert rows == []

    async def test_revoked_token_cannot_be_accepted(
        self, client, db_session, sent_emails
    ):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]
        created = await _invite(
            client, owner["access_token"], workspace["id"], "newhire@acme.test"
        )
        raw = _raw_token(sent_emails[-1])

        listed = await client.get(
            f"/api/v1/workspaces/{workspace['id']}/invitations",
            headers=_bearer(owner["access_token"]),
        )
        assert listed.status_code == 200
        assert listed.json()["items"][0]["status"] == "pending"

        revoked = await client.delete(
            f"/api/v1/workspaces/{workspace['id']}/invitations/{created.json()['invitation_id']}",
            headers=_bearer(owner["access_token"]),
        )
        assert revoked.status_code == 200
        assert revoked.json()["status"] == "revoked"

        res = await client.post(
            "/api/v1/auth/signup",
            json={
                "email": "newhire@acme.test",
                "password": "StrongPass123!",
                "invitation_token": raw,
            },
        )
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "invitation_invalid"


class TestInvitationAudit:
    async def test_create_and_accept_write_audit_events(
        self, client, db_session, sent_emails
    ):
        owner = await _signup(client, "owner@acme.test")
        workspace = (await _workspaces(client, owner["access_token"]))[0]
        await _invite(
            client, owner["access_token"], workspace["id"], "newhire@acme.test"
        )
        await _signup(
            client, "newhire@acme.test", invitation_token=_raw_token(sent_emails[-1])
        )

        rows = (
            await db_session.execute(
                text(
                    "SELECT action FROM audit_events "
                    "WHERE action IN ('workspace.invitation_created', "
                    "'workspace.invitation_accepted')"
                )
            )
        ).scalars().all()
        assert sorted(rows) == [
            "workspace.invitation_accepted",
            "workspace.invitation_created",
        ]
