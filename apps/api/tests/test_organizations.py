import uuid
import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


@pytest.fixture
def captured_invitations(monkeypatch) -> list[dict]:
    """Capture invitation emails instead of touching a provider.

    A2 replaced "add a member" with a real invitation: a row, an email and an
    acceptance. These tests use an invitation only to put a *second* account in
    the owner's tenant -- since A1 every standalone signup lands in its own
    personal tenant, so an account that merely signed up is a cross-tenant
    principal and cannot exercise an intra-tenant role matrix at all. They
    therefore follow the real flow: the owner records a workspace invitation,
    the invitee signs up presenting the token, and the membership is written by
    the signup.
    """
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


async def _account_in_owner_tenant(
    client: AsyncClient,
    email: str,
    owner_headers: dict,
    invitations: list[dict],
) -> tuple[str, dict]:
    """Create an account in the owner's tenant; return ``(user_id, headers)``.

    The invitation role is ``member`` on purpose: a workspace administrator
    outranks every organization role, so an invited admin would inherit the
    organization under test and the role matrix would not be exercised.
    """
    workspace = await client.post(
        "/api/v1/workspaces",
        json={"name": "Organization Test Workspace"},
        headers=owner_headers,
    )
    assert workspace.status_code == 201, workspace.text
    workspace_id = workspace.json()["id"]

    invited = await client.post(
        f"/api/v1/workspaces/{workspace_id}/invitations",
        json={"email": email, "role": "member"},
        headers=owner_headers,
    )
    assert invited.status_code == 202, invited.text
    assert invitations, "no invitation email was delivered"
    invite_token = invitations[-1]["invite_url"].rsplit("/", 1)[-1]

    signup = await client.post(
        "/api/v1/auth/signup",
        json={
            "email": email,
            "password": "TestPassword123!",
            "name": email.split("@")[0],
            "invitation_token": invite_token,
        },
    )
    assert signup.status_code == 201, signup.text
    body = signup.json()
    return body["user"]["id"], {"Authorization": f"Bearer {body['access_token']}"}


class TestOrganizations:
    """Test enterprise organization hierarchy, membership, and cycle detection."""

    async def test_create_and_get_organization_tree(
        self, client: AsyncClient, auth_headers: dict
    ):
        # 1. Create root organization
        root_res = await client.post(
            "/api/v1/organizations",
            json={
                "name": "Acme Global",
                "type": "organization",
            },
            headers=auth_headers,
        )
        assert root_res.status_code == 201, root_res.text
        root_data = root_res.json()
        root_id = root_data["id"]
        assert root_data["name"] == "Acme Global"
        assert root_data["type"] == "organization"

        # 2. Create child department
        dept_res = await client.post(
            "/api/v1/organizations",
            json={
                "name": "Engineering",
                "type": "department",
                "parent_id": root_id,
            },
            headers=auth_headers,
        )
        assert dept_res.status_code == 201
        dept_id = dept_res.json()["id"]

        # 3. Create sub-team under department
        team_res = await client.post(
            "/api/v1/organizations",
            json={
                "name": "Core Platform",
                "type": "team",
                "parent_id": dept_id,
            },
            headers=auth_headers,
        )
        assert team_res.status_code == 201
        team_id = team_res.json()["id"]

        # 4. Fetch tree and assert hierarchical nesting
        tree_res = await client.get(
            "/api/v1/organizations/tree",
            headers=auth_headers,
        )
        assert tree_res.status_code == 200
        tree = tree_res.json()["items"]
        assert len(tree) >= 1

        root_in_tree = next((node for node in tree if node["id"] == root_id), None)
        assert root_in_tree is not None
        assert len(root_in_tree["children"]) >= 1

        dept_in_tree = next(
            (c for c in root_in_tree["children"] if c["id"] == dept_id), None
        )
        assert dept_in_tree is not None
        assert len(dept_in_tree["children"]) >= 1
        assert dept_in_tree["children"][0]["id"] == team_id

    async def test_prevent_cycle_in_organization_tree(
        self, client: AsyncClient, auth_headers: dict
    ):
        # Create Node A
        res_a = await client.post(
            "/api/v1/organizations",
            json={"name": "Org A", "type": "organization"},
            headers=auth_headers,
        )
        id_a = res_a.json()["id"]

        # Create Node B child of A
        res_b = await client.post(
            "/api/v1/organizations",
            json={"name": "Dept B", "type": "department", "parent_id": id_a},
            headers=auth_headers,
        )
        id_b = res_b.json()["id"]

        # Attempt to make Node A child of Node B -> Cycle error 400
        cycle_res = await client.patch(
            f"/api/v1/organizations/{id_a}",
            json={"parent_id": id_b},
            headers=auth_headers,
        )
        assert cycle_res.status_code == 400
        error_msg = cycle_res.json().get("error", {}).get("message", "")
        assert "cycle" in error_msg.lower()

        # Attempt to make Node A child of itself -> Cycle error 400
        self_cycle_res = await client.patch(
            f"/api/v1/organizations/{id_a}",
            json={"parent_id": id_a},
            headers=auth_headers,
        )
        assert self_cycle_res.status_code == 400

    async def test_organization_membership_lifecycle(
        self, client: AsyncClient, auth_headers: dict, captured_invitations: list[dict]
    ):
        # Create organization
        org_res = await client.post(
            "/api/v1/organizations",
            json={"name": "Design Studio", "type": "department"},
            headers=auth_headers,
        )
        org_id = org_res.json()["id"]

        # A member in the *same* tenant.
        member_uid, _member_headers = await _account_in_owner_tenant(
            client, "designer@vaeloom.test", auth_headers, captured_invitations
        )

        add_res = await client.post(
            f"/api/v1/organizations/{org_id}/members",
            json={"user_id": member_uid, "role": "lead"},
            headers=auth_headers,
        )
        assert add_res.status_code == 201
        assert add_res.json()["role"] == "lead"
        assert add_res.json()["user_id"] == member_uid

        # List members.
        # The creator is enrolled as `owner` at creation time, so the org is
        # administrable from the moment it exists. A member-less org would make
        # every subsequent mutation by its own creator a 403.
        members_res = await client.get(
            f"/api/v1/organizations/{org_id}/members",
            headers=auth_headers,
        )
        assert members_res.status_code == 200
        members = members_res.json()["items"]
        assert len(members) == 2
        by_user = {m["user_id"]: m for m in members}
        assert by_user[member_uid]["role"] == "lead"
        owners = [m for m in members if m["role"] == "owner"]
        assert len(owners) == 1
        creator_uid = owners[0]["user_id"]
        assert creator_uid != member_uid

        # Remove the added member
        del_res = await client.delete(
            f"/api/v1/organizations/{org_id}/members/{member_uid}",
            headers=auth_headers,
        )
        assert del_res.status_code == 200
        assert del_res.json()["ok"] is True

        # The creator/owner must remain: the org cannot be left ownerless.
        after_res = await client.get(
            f"/api/v1/organizations/{org_id}/members",
            headers=auth_headers,
        )
        remaining = after_res.json()["items"]
        assert len(remaining) == 1
        assert remaining[0]["user_id"] == creator_uid
        assert remaining[0]["role"] == "owner"

    async def test_delete_organization(
        self, client: AsyncClient, auth_headers: dict
    ):
        org_res = await client.post(
            "/api/v1/organizations",
            json={"name": "Temporary Team", "type": "team"},
            headers=auth_headers,
        )
        org_id = org_res.json()["id"]

        del_res = await client.delete(
            f"/api/v1/organizations/{org_id}",
            headers=auth_headers,
        )
        assert del_res.status_code == 200
        assert del_res.json()["ok"] is True

    async def test_organization_invitations_and_domain_whitelist(
        self, client: AsyncClient, auth_headers: dict, captured_invitations: list[dict]
    ):
        # 1. Create org with allowed domains
        org_res = await client.post(
            "/api/v1/organizations",
            json={
                "name": "Enterprise Security Unit",
                "type": "organization",
                "allowed_domains": ["acme.corp", "enterprise.org"],
                "default_role": "member",
            },
            headers=auth_headers,
        )
        assert org_res.status_code == 201
        org_id = org_res.json()["id"]

        # 2. Try inviting email with disallowed domain -> 400
        bad_invite_res = await client.post(
            f"/api/v1/organizations/{org_id}/invitations",
            json={"email": "intruder@hacker.io", "role": "admin"},
            headers=auth_headers,
        )
        assert bad_invite_res.status_code == 400
        assert "domain" in bad_invite_res.json().get("error", {}).get("message", "").lower()

        # 3. Invite valid email with allowed domain -> 201
        good_invite_res = await client.post(
            f"/api/v1/organizations/{org_id}/invitations",
            json={"email": "alice@acme.corp", "role": "lead"},
            headers=auth_headers,
        )
        assert good_invite_res.status_code == 201
        invite_data = good_invite_res.json()
        assert invite_data["email"] == "alice@acme.corp"
        assert invite_data["role"] == "lead"
        assert invite_data["status"] == "pending"
        raw_token = invite_data["token"]
        invitation_id = invite_data["id"]

        # 4. List invitations
        list_res = await client.get(
            f"/api/v1/organizations/{org_id}/invitations",
            headers=auth_headers,
        )
        assert list_res.status_code == 200
        items = list_res.json()["items"]
        assert len(items) >= 1
        assert any(i["id"] == invitation_id for i in items)

        # 5. Bring a new user into the tenant and accept the invitation
        alice_uid, alice_headers = await _account_in_owner_tenant(
            client, "alice@acme.corp", auth_headers, captured_invitations
        )

        accept_res = await client.post(
            f"/api/v1/organizations/invitations/{raw_token}/accept",
            headers=alice_headers,
        )
        assert accept_res.status_code == 200
        assert accept_res.json()["status"] == "accepted"
        assert accept_res.json()["role"] == "lead"

        # 6. Verify Alice is now in the members list
        members_res = await client.get(
            f"/api/v1/organizations/{org_id}/members",
            headers=auth_headers,
        )
        assert members_res.status_code == 200
        m_items = members_res.json()["items"]
        assert any(m["email"] == "alice@acme.corp" and m["role"] == "lead" for m in m_items)

        # 7. Create another invitation and revoke it
        inv2_res = await client.post(
            f"/api/v1/organizations/{org_id}/invitations",
            json={"email": "bob@enterprise.org", "role": "member"},
            headers=auth_headers,
        )
        assert inv2_res.status_code == 201
        inv2_id = inv2_res.json()["id"]

        revoke_res = await client.delete(
            f"/api/v1/organizations/invitations/{inv2_id}",
            headers=auth_headers,
        )
        assert revoke_res.status_code == 200
        assert revoke_res.json()["ok"] is True

    async def test_department_rbac_permissions(
        self, client: AsyncClient, auth_headers: dict, db_session, captured_invitations: list[dict]
    ):
        from api.services.organization_service import OrganizationService
        import uuid

        # Create Org Unit
        res = await client.post(
            "/api/v1/organizations",
            json={"name": "Finance Dept", "type": "department"},
            headers=auth_headers,
        )
        org_id = uuid.UUID(res.json()["id"])

        # A viewer in the same tenant
        viewer_uid, _viewer_headers = await _account_in_owner_tenant(
            client, "viewer@finance.test", auth_headers, captured_invitations
        )
        viewer_id = uuid.UUID(viewer_uid)

        # Add viewer with 'viewer' role
        added = await client.post(
            f"/api/v1/organizations/{org_id}/members",
            json={"user_id": str(viewer_id), "role": "viewer"},
            headers=auth_headers,
        )
        assert added.status_code == 201, added.text

        # Verify check_org_permission
        assert await OrganizationService.check_org_permission(db_session, org_id, viewer_id, "viewer") is True
        assert await OrganizationService.check_org_permission(db_session, org_id, viewer_id, "admin") is False


    async def test_role_matrix_denies_unauthorized_mutations(
        self, client: AsyncClient, auth_headers: dict, captured_invitations: list[dict]
    ):
        """Negative control: a low-privilege member must be refused, not silently ignored.

        Before the role dependency existed every mutation depended only on
        `get_current_user`, so a viewer could add members, invite users, patch the
        org, and delete it. Each case below asserts the exact 403.

        The actor is a member of the *same* tenant, so the denials below are
        about the organization role and nothing else -- a cross-tenant caller
        would be stopped by the tenant filter before the role check.
        """
        org_res = await client.post(
            "/api/v1/organizations",
            json={"name": "Guarded Dept", "type": "department"},
            headers=auth_headers,
        )
        assert org_res.status_code == 201
        org_id = org_res.json()["id"]

        low_id, low_headers = await _account_in_owner_tenant(
            client, "lowpriv@guarded.test", auth_headers, captured_invitations
        )

        # Enroll the low-privilege user as `member` (below the `admin` threshold).
        add = await client.post(
            f"/api/v1/organizations/{org_id}/members",
            json={"user_id": low_id, "role": "member"},
            headers=auth_headers,
        )
        assert add.status_code == 201

        # Every mutation below must be refused with an exact 403.
        denied = {
            "patch_org": await client.patch(
                f"/api/v1/organizations/{org_id}",
                json={"name": "Renamed By Member"},
                headers=low_headers,
            ),
            "add_member": await client.post(
                f"/api/v1/organizations/{org_id}/members",
                json={"user_id": str(uuid.uuid4()), "role": "viewer"},
                headers=low_headers,
            ),
            "remove_member": await client.delete(
                f"/api/v1/organizations/{org_id}/members/{low_id}",
                headers=low_headers,
            ),
            "create_invitation": await client.post(
                f"/api/v1/organizations/{org_id}/invitations",
                json={"email": "victim@guarded.test", "role": "member"},
                headers=low_headers,
            ),
            "list_invitations": await client.get(
                f"/api/v1/organizations/{org_id}/invitations",
                headers=low_headers,
            ),
            "delete_org": await client.delete(
                f"/api/v1/organizations/{org_id}",
                headers=low_headers,
            ),
        }
        for name, response in denied.items():
            assert response.status_code == 403, f"{name} returned {response.status_code}"

        # A member may still read the member list (viewer threshold).
        allowed = await client.get(
            f"/api/v1/organizations/{org_id}/members",
            headers=low_headers,
        )
        assert allowed.status_code == 200

    async def test_admin_cannot_grant_owner(
        self, client: AsyncClient, auth_headers: dict, captured_invitations: list[dict]
    ):
        """Negative control: `admin` must not be able to mint an `owner`.

        The org creator holds `owner`, so it can grant owner. A separately
        enrolled `admin` must be refused.
        """
        org_res = await client.post(
            "/api/v1/organizations",
            json={"name": "Escalation Dept", "type": "department"},
            headers=auth_headers,
        )
        org_id = org_res.json()["id"]

        admin_id, admin_headers = await _account_in_owner_tenant(
            client, "deptadmin@guarded.test", auth_headers, captured_invitations
        )

        enrolled = await client.post(
            f"/api/v1/organizations/{org_id}/members",
            json={"user_id": admin_id, "role": "admin"},
            headers=auth_headers,
        )
        assert enrolled.status_code == 201

        target_id, _target_headers = await _account_in_owner_tenant(
            client, "escalation-target@guarded.test", auth_headers, captured_invitations
        )

        # admin -> owner must be refused
        escalate = await client.post(
            f"/api/v1/organizations/{org_id}/members",
            json={"user_id": target_id, "role": "owner"},
            headers=admin_headers,
        )
        assert escalate.status_code == 403

        # admin -> admin is allowed (equal rank)
        peer = await client.post(
            f"/api/v1/organizations/{org_id}/members",
            json={"user_id": target_id, "role": "admin"},
            headers=admin_headers,
        )
        assert peer.status_code == 201

    async def test_unknown_role_is_rejected(self, client: AsyncClient, auth_headers: dict):
        """Roles are a closed set; an unrecognised role must fail validation."""
        org_res = await client.post(
            "/api/v1/organizations",
            json={"name": "Validation Dept", "type": "department"},
            headers=auth_headers,
        )
        org_id = org_res.json()["id"]

        bad = await client.post(
            f"/api/v1/organizations/{org_id}/members",
            json={"user_id": str(uuid.uuid4()), "role": "superuser"},
            headers=auth_headers,
        )
        assert bad.status_code == 422

        bad_invite = await client.post(
            f"/api/v1/organizations/{org_id}/invitations",
            json={"email": "x@guarded.test", "role": "root"},
            headers=auth_headers,
        )
        assert bad_invite.status_code == 422

    async def test_invitation_is_bound_to_invited_email(
        self, client: AsyncClient, auth_headers: dict, captured_invitations: list[dict]
    ):
        """Negative control: a token must not be redeemable by a different account."""
        org_res = await client.post(
            "/api/v1/organizations",
            json={"name": "Bound Invite Dept", "type": "department"},
            headers=auth_headers,
        )
        org_id = org_res.json()["id"]

        invite = await client.post(
            f"/api/v1/organizations/{org_id}/invitations",
            json={"email": "intended@bound.test", "role": "member"},
            headers=auth_headers,
        )
        assert invite.status_code == 201
        token = invite.json()["token"]

        # A different account holding the token must be refused with 403. It
        # lives in the same tenant, so the refusal is unambiguously about the
        # email binding and not about the tenant.
        _attacker_id, attacker_headers = await _account_in_owner_tenant(
            client, "attacker@bound.test", auth_headers, captured_invitations
        )
        wrong_account = await client.post(
            f"/api/v1/organizations/invitations/{token}/accept",
            headers=attacker_headers,
        )
        assert wrong_account.status_code == 403

        # The intended recipient succeeds.
        _intended_id, intended_headers = await _account_in_owner_tenant(
            client, "intended@bound.test", auth_headers, captured_invitations
        )
        ok = await client.post(
            f"/api/v1/organizations/invitations/{token}/accept",
            headers=intended_headers,
        )
        assert ok.status_code == 200

        # Replay of the same token must fail: single-use invariant.
        replay = await client.post(
            f"/api/v1/organizations/invitations/{token}/accept",
            headers=intended_headers,
        )
        assert replay.status_code == 400
