"""The create-memory workspace fallback, pinned as it actually behaves.

Audit finding F-5. The route used to answer ``400`` with the message
"Workspace ownership is mandatory" while silently substituting the caller's
first workspace whenever the request named none. Both halves were wrong to
read: the fallback is real, and the message described a rule the code did not
enforce.

The audit's working agreement is to fix the dishonesty, not to change
authorization. So these tests pin the fallback (it is load-bearing: the demo
and the Trigger tasks both rely on it) and pin that the only ``400`` is the
case where the account genuinely has no workspace to fall back to.

One fact this file had to learn the hard way: **signup already provisions a
personal workspace** (``<email>'s Workspace``). So the fallback is reachable
for every account, and the 400 is a defensive branch that only fires after the
rows are gone -- which is how the second test reaches it.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from api.models.schema import Workspace, WorkspaceUser

pytestmark = pytest.mark.asyncio


async def _signup(client: AsyncClient) -> dict:
    res = await client.post(
        "/api/v1/auth/signup",
        json={
            "email": f"memfallback-{uuid.uuid4().hex[:8]}@test.com",
            "password": "TestPassword123!",
        },
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


async def _workspaces(client: AsyncClient, headers: dict) -> list[dict]:
    res = await client.get("/api/v1/workspaces", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def _payload() -> dict:
    return {"type": "profile", "title": "Fallback", "content": "Body"}


class TestCreateMemoryWorkspaceFallback:
    async def test_the_fallback_picks_the_first_owned_workspace_not_the_newest(
        self, client: AsyncClient
    ):
        """No header, no body workspace id -- and *which* workspace it lands in.

        The personal workspace signup provisions is the oldest, so it wins over
        one created afterwards. Pinning the winner, not just "some workspace",
        is what makes this a regression test for the substitution rule.
        """
        headers = await _signup(client)
        provisioned = await _workspaces(client, headers)
        assert len(provisioned) == 1, provisioned
        first_id = provisioned[0]["id"]

        created = await client.post(
            "/api/v1/workspaces", json={"name": "Second Workspace"}, headers=headers
        )
        assert created.status_code == 201, created.text
        assert created.json()["id"] != first_id

        res = await client.post("/api/v1/memories", json=_payload(), headers=headers)

        assert res.status_code == 201, res.text
        assert res.json()["workspace_id"] == first_id

    async def test_the_only_400_is_an_account_with_no_workspace_at_all(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """The message may not claim a rule the code does not enforce.

        Signup always provisions a workspace, so the 400 branch is unreachable
        over HTTP until the rows are removed. Removing them is the point: this
        is the *only* state in which the branch fires, and the detail has to say
        so instead of claiming ownership is mandatory.
        """
        headers = await _signup(client)
        owned = await _workspaces(client, headers)
        assert len(owned) == 1, owned
        user_id = uuid.UUID(owned[0]["user_id"])

        await db_session.execute(delete(WorkspaceUser).where(WorkspaceUser.user_id == user_id))
        await db_session.execute(delete(Workspace).where(Workspace.user_id == user_id))
        await db_session.commit()

        res = await client.post("/api/v1/memories", json=_payload(), headers=headers)

        assert res.status_code == 400, res.text
        detail = res.json()["detail"]
        assert "no workspace to fall back to" in detail
        assert "mandatory" not in detail.lower()
