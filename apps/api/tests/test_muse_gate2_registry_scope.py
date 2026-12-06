"""Gate 2 proof: agent-registry endpoints tenant/workspace scoping.

Threat model (verified): the agent registry is tenant-scoped (list/get/run
filter by tenant), but update/deactivate previously ignored tenant entirely,
and run/execute ignored workspace binding + status. Proven at HTTP level
below; the tenant dimension is additionally proven at service level.

Post-A1 reality (this file was rewritten for it): every standalone signup
provisions its own *personal tenant*, so two accounts that merely signed up
are genuinely cross-tenant principals. That is what makes the HTTP-level
tenant proof possible -- the original version of this file could not reach a
cross-tenant actor at all, because signup minted everyone into one shared
"default" tenant, so it could only assert the same-tenant dimension and
carried a comment saying so.

Two dimensions are therefore asserted separately, and both are load-bearing:

* cross-tenant (two standalone signups) -- the registry row is invisible, so
  update/deactivate/run all fail closed with 404;
* same-tenant (the second account is admitted through the real workspace
  invitation flow) -- the registry is tenant-shared by design, so a member of
  the same tenant CAN manage the row.

After the fix these assert fail-closed; they are permanent regression tests.
"""
import uuid

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


@pytest.fixture
def captured_invitations(monkeypatch) -> list[dict]:
    """Capture invitation emails instead of touching a provider.

    Used only to place a *second* account inside the owner's tenant. Since A1
    a standalone signup lands in its own personal tenant, so an account that
    merely signed up cannot exercise an intra-tenant role matrix at all. The
    helper therefore follows the real flow: the owner records a workspace
    invitation, the invitee signs up presenting the token, and the membership
    is written by the signup.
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


async def _signup(client: AsyncClient, email: str):
    res = await client.post("/api/v1/auth/signup", json={"email": email, "password": "TestPass1234!"})
    assert res.status_code == 201, res.text
    token = res.json()["access_token"]
    ws = await client.get("/api/v1/workspaces", headers={"Authorization": f"Bearer {token}"})
    assert ws.status_code == 200, ws.text
    return token, ws.json()[0]["id"]


async def _account_in_owner_tenant(
    client: AsyncClient,
    email: str,
    owner_headers: dict,
    invitations: list[dict],
) -> dict:
    """Create an account in the owner's tenant; return its auth headers.

    The invitation role is ``member``: a workspace administrator outranks
    every registry role, so an invited admin would not exercise the
    same-tenant member semantics the registry documents.
    """
    workspace = await client.post(
        "/api/v1/workspaces",
        json={"name": "Registry Scope Workspace"},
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
    return {"Authorization": f"Bearer {body['access_token']}"}


async def test_cross_tenant_agent_update_denied(
    client: AsyncClient, captured_invitations: list[dict]
):
    """A foreign tenant cannot update the row; a same-tenant member can."""
    tok_a, _ = await _signup(client, f"grego_a_{uuid.uuid4().hex[:6]}@test.com")
    tok_b, _ = await _signup(client, f"grego_b_{uuid.uuid4().hex[:6]}@test.com")
    ha = {"Authorization": f"Bearer {tok_a}"}
    hb = {"Authorization": f"Bearer {tok_b}"}
    cr = await client.post("/api/v1/agents", headers=ha,
                           json={"name": "victim", "description": "d", "config": {}, "category": "t"})
    assert cr.status_code == 201, cr.text
    aid = cr.json()["id"]

    # Cross-tenant (A1: a standalone signup is its own tenant): the row is
    # invisible, so the write fails closed with 404. A 403 would confirm the
    # id exists in *some* tenant and turn the endpoint into a cross-tenant
    # existence oracle.
    up = await client.put(f"/api/v1/agents/{aid}", headers=hb,
                          json={"description": "editor"})
    assert up.status_code == 404, up.text

    # The owner still sees a coherent row (no silent cross-writer corruption).
    gt = await client.get(f"/api/v1/agents/{aid}", headers=ha)
    assert gt.status_code == 200, gt.text
    assert gt.json()["description"] == "d"

    # Same-tenant control: the registry is tenant-shared by design, so a
    # member of the same tenant may manage it.
    hc = await _account_in_owner_tenant(
        client, f"grego_c_{uuid.uuid4().hex[:6]}@test.com", ha, captured_invitations
    )
    same = await client.put(f"/api/v1/agents/{aid}", headers=hc,
                            json={"description": "editor"})
    assert same.status_code == 200, same.text
    gt2 = await client.get(f"/api/v1/agents/{aid}", headers=ha)
    assert gt2.status_code == 200, gt2.text
    assert gt2.json()["description"] == "editor"


async def test_cross_tenant_agent_deactivate_denied(
    client: AsyncClient, db_session, captured_invitations: list[dict]
):
    """A foreign tenant cannot deactivate the row; a same-tenant member can."""
    tok_a, _ = await _signup(client, f"gregd_a_{uuid.uuid4().hex[:6]}@test.com")
    tok_b, _ = await _signup(client, f"gregd_b_{uuid.uuid4().hex[:6]}@test.com")
    ha = {"Authorization": f"Bearer {tok_a}"}
    hb = {"Authorization": f"Bearer {tok_b}"}
    cr = await client.post("/api/v1/agents", headers=ha,
                           json={"name": "victim2", "description": "d", "config": {}, "category": "t"})
    assert cr.status_code == 201, cr.text
    aid = cr.json()["id"]

    # Cross-tenant deactivate must fail closed and leave the row active.
    dl = await client.delete(f"/api/v1/agents/{aid}", headers=hb)
    assert dl.status_code == 404, dl.text
    still = await client.get(f"/api/v1/agents/{aid}", headers=ha)
    assert still.status_code == 200, still.text
    assert still.json()["status"] == "active"

    # Same-tenant control: a member of the owning tenant may deactivate it.
    hc = await _account_in_owner_tenant(
        client, f"gregd_c_{uuid.uuid4().hex[:6]}@test.com", ha, captured_invitations
    )
    dl2 = await client.delete(f"/api/v1/agents/{aid}", headers=hc)
    assert dl2.status_code == 204, dl2.text

    # Tenant dimension (service level): a foreign tenant resolves nothing.
    import uuid as _uuid
    from api.models.schema import Agent
    from api.services.agent_service import agent_service
    from sqlalchemy import select
    row = (await db_session.execute(select(Agent).where(Agent.id == _uuid.UUID(aid)))).scalar_one()
    row.status = "active"
    await db_session.commit()
    other_tenant = _uuid.uuid4()
    assert await agent_service.deactivate_agent(_uuid.UUID(aid), db_session, str(other_tenant)) is False
    assert await agent_service.get_agent(db_session, _uuid.UUID(aid), str(other_tenant)) is None


async def test_cross_workspace_agent_run_denied(client: AsyncClient):
    """Caller-supplied BYOK workspace the caller is NOT a member of must fail
    closed (membership enforced on the override). Own workspace still works."""
    tok_a, ws_a = await _signup(client, f"gregr_a_{uuid.uuid4().hex[:6]}@test.com")
    tok_b, ws_b = await _signup(client, f"gregr_b_{uuid.uuid4().hex[:6]}@test.com")
    ha = {"Authorization": f"Bearer {tok_a}"}
    hb = {"Authorization": f"Bearer {tok_b}"}
    cr = await client.post("/api/v1/agents", headers=ha,
                           json={"name": "wsvictim", "description": "d", "config": {}, "category": "t"})
    assert cr.status_code == 201, cr.text
    aid = cr.json()["id"]

    # A foreign tenant cannot even see the agent, so the run fails closed.
    foreign = await client.post(f"/api/v1/agents/{aid}/run", headers=hb,
                                json={"input": {"text": "hi", "workspace_id": ws_b}})
    assert foreign.status_code == 404, (
        f"cross-tenant run must fail closed, got {foreign.status_code}: {foreign.text[:200]}"
    )

    # Workspace dimension: B owns an agent (the registry binds by tenant, not
    # by workspace), and supplies a workspace override it is not a member of.
    own = await client.post("/api/v1/agents", headers=hb,
                            json={"name": "wsowner", "description": "d", "config": {}, "category": "t"})
    assert own.status_code == 201, own.text
    own_aid = own.json()["id"]
    rn = await client.post(f"/api/v1/agents/{own_aid}/run", headers=hb,
                           json={"input": {"text": "hi", "workspace_id": ws_a}})
    assert rn.status_code == 404, f"foreign-workspace run must fail closed, got {rn.status_code}: {rn.text[:200]}"
    # Own workspace context still executes (no regression for legitimate use).
    ok = await client.post(f"/api/v1/agents/{own_aid}/run", headers=hb,
                           json={"input": {"text": "hi", "workspace_id": ws_b}})
    assert ok.status_code == 200, f"own-workspace run must work, got {ok.status_code}: {ok.text[:200]}"


async def test_cross_tenant_agent_scope_denied(db_session):
    """Service layer: tenant mismatch must resolve to nothing (fail closed),
    for update, deactivate, and execution lookup."""
    import uuid as _uuid
    from api.models.schema import Agent
    from api.services.agent_service import agent_service

    tid_a, tid_b = _uuid.uuid4(), _uuid.uuid4()
    ag = Agent(id=_uuid.uuid4(), name="t-scoped", description="d", category="t",
               config={}, status="active", tenant_id=tid_a)
    db_session.add(ag)
    await db_session.commit()

    from api.schemas.agent import AgentUpdate
    assert await agent_service.update_agent(
        ag.id, AgentUpdate(description="x"), db_session, str(tid_b)) is None
    assert await agent_service.deactivate_agent(ag.id, db_session, str(tid_b)) is False
    assert await agent_service.get_agent(db_session, ag.id, str(tid_b)) is None
    # Same-tenant control still works.
    assert await agent_service.get_agent(db_session, ag.id, str(tid_a)) is not None


async def test_inactive_agent_run_denied(client: AsyncClient):
    tok_a, _ = await _signup(client, f"gregi_{uuid.uuid4().hex[:6]}@test.com")
    ha = {"Authorization": f"Bearer {tok_a}"}
    cr = await client.post("/api/v1/agents", headers=ha,
                           json={"name": "sleepy", "description": "d", "config": {}, "category": "t"})
    assert cr.status_code == 201, cr.text
    aid = cr.json()["id"]
    off = await client.put(f"/api/v1/agents/{aid}", headers=ha, json={"status": "inactive"})
    assert off.status_code == 200, off.text
    rn = await client.post(f"/api/v1/agents/{aid}/run", headers=ha, json={"input": {"text": "hi"}})
    assert rn.status_code == 404, f"inactive agent run must fail closed, got {rn.status_code}: {rn.text[:200]}"
    ex = await client.post(f"/api/v1/agents/{aid}/execute", headers=ha, json={"input": {"text": "hi"}})
    assert ex.status_code == 404, f"inactive agent execute must fail closed, got {ex.status_code}: {ex.text[:200]}"
