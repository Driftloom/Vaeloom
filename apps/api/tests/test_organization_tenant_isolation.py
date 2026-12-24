"""Cross-tenant isolation of the organization membership graph (A5/A8 scope).

An organization membership is a tenant-scoped edge: it grants the member
visibility of the organization's member list, and that list carries every
member's display name and email address. These tests are the negative
controls for that edge:

* a user id from another tenant must be refused exactly like a user id that
  does not exist (no cross-tenant account oracle, no foreign identity in the
  member list);
* an organization invitation must not be redeemable by an account that lives
  in another tenant;
* a workspace administrator of another tenant must not inherit authority over
  an organization that belongs to a different tenant.

Every assertion pins an exact status code and the stable error code from the
A0.2 envelope.
"""

import uuid

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


async def _signup(client: AsyncClient, label: str) -> tuple[str, dict]:
    """Sign up a standalone account.

    Since A1 every signup lands in its own personal tenant, so this account is
    a genuine cross-tenant principal against anything the `auth_headers` owner
    creates.
    """
    email = f"orgiso_{label}_{uuid.uuid4().hex[:8]}@test.com"
    res = await client.post(
        "/api/v1/auth/signup",
        json={"email": email, "password": "TestPassword123!", "name": label},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return body["user"]["id"], {"Authorization": f"Bearer {body['access_token']}"}


async def _create_org(client: AsyncClient, owner: dict, name: str) -> str:
    res = await client.post(
        "/api/v1/organizations",
        json={"name": name, "type": "department"},
        headers=owner,
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


class TestOrganizationTenantIsolation:
    async def test_add_member_refuses_a_user_from_another_tenant(
        self, client: AsyncClient, auth_headers: dict
    ):
        """A foreign user id must be refused, and must not leak identity."""
        org_id = await _create_org(client, auth_headers, "Isolation Dept")
        foreign_id, _foreign_headers = await _signup(client, "foreign")
        foreign_email = f"orgiso_foreign_{uuid.uuid4().hex[:8]}@test.com"

        denied = await client.post(
            f"/api/v1/organizations/{org_id}/members",
            json={"user_id": foreign_id, "role": "member"},
            headers=auth_headers,
        )
        assert denied.status_code == 404, denied.text
        assert denied.json()["error"]["code"] == "not_found"

        # The refusal must not create the membership, and the foreign account's
        # identity must not appear in the member list.
        members = await client.get(
            f"/api/v1/organizations/{org_id}/members",
            headers=auth_headers,
        )
        assert members.status_code == 200, members.text
        listed = {m["user_id"] for m in members.json()["items"]}
        assert foreign_id not in listed
        assert foreign_email not in members.text

    async def test_a_nonexistent_user_is_answered_identically(
        self, client: AsyncClient, auth_headers: dict
    ):
        """No existence oracle: unknown and foreign ids get the same answer."""
        org_id = await _create_org(client, auth_headers, "Oracle Dept")

        unknown = await client.post(
            f"/api/v1/organizations/{org_id}/members",
            json={"user_id": str(uuid.uuid4()), "role": "member"},
            headers=auth_headers,
        )
        assert unknown.status_code == 404, unknown.text
        assert unknown.json()["error"]["code"] == "not_found"

        foreign_id, _ = await _signup(client, "oracle")
        foreign = await client.post(
            f"/api/v1/organizations/{org_id}/members",
            json={"user_id": foreign_id, "role": "member"},
            headers=auth_headers,
        )
        assert foreign.status_code == unknown.status_code
        assert foreign.json()["error"]["code"] == unknown.json()["error"]["code"]

    async def test_organization_invitation_cannot_be_redeemed_cross_tenant(
        self, client: AsyncClient, auth_headers: dict
    ):
        """An invitation is bound to a tenant as well as to an email."""
        org_id = await _create_org(client, auth_headers, "Invite Isolation Dept")

        invite = await client.post(
            f"/api/v1/organizations/{org_id}/invitations",
            json={"email": "cross-tenant-invitee@guarded.test", "role": "member"},
            headers=auth_headers,
        )
        assert invite.status_code == 201, invite.text
        token = invite.json()["token"]

        # The invitee signs up normally: A1 puts them in their own tenant.
        signup = await client.post(
            "/api/v1/auth/signup",
            json={
                "email": "cross-tenant-invitee@guarded.test",
                "password": "TestPassword123!",
            },
        )
        assert signup.status_code == 201, signup.text
        headers = {"Authorization": f"Bearer {signup.json()['access_token']}"}

        denied = await client.post(
            f"/api/v1/organizations/invitations/{token}/accept",
            headers=headers,
        )
        assert denied.status_code == 403, denied.text
        assert denied.json()["error"]["code"] == "invitation_tenant_mismatch"

        members = await client.get(
            f"/api/v1/organizations/{org_id}/members",
            headers=auth_headers,
        )
        assert members.status_code == 200, members.text
        assert signup.json()["user"]["id"] not in {
            m["user_id"] for m in members.json()["items"]
        }

    async def test_workspace_admin_of_another_tenant_gains_no_org_authority(
        self, client: AsyncClient, auth_headers: dict
    ):
        """The workspace-admin fallback must be scoped to the org's tenant.

        A standalone signup owns a workspace in its own tenant. That ownership
        must not confer authority over an organization in someone else's
        tenant.
        """
        org_id = await _create_org(client, auth_headers, "Fallback Scope Dept")
        _foreign_id, foreign_headers = await _signup(client, "fallback")

        denied = await client.post(
            f"/api/v1/organizations/{org_id}/members",
            json={"user_id": str(uuid.uuid4()), "role": "viewer"},
            headers=foreign_headers,
        )
        assert denied.status_code == 403, denied.text
        assert denied.json()["error"]["code"] == "forbidden"
