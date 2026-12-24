"""Workspace access check — the owner must survive a second member.

``check_user_workspace_access`` outer-joins ``workspace_users``, so the
result carries one row per membership. The owner matches the
``Workspace.user_id`` branch on every one of those rows, so a workspace with
two members produced two rows. The check used ``scalar_one_or_none()``,
which demands exactly one row: the owner of any workspace that had a second
member (i.e. every workspace that had accepted an invitation) got a
``MultipleResultsFound`` 500 instead of access.

These tests pin the three answers the check must give: the owner keeps
access, a member keeps access, and a stranger gets nothing.
"""

import uuid

import pytest

from api.middleware.tenant import check_user_workspace_access
from api.models.schema import User, Workspace, WorkspaceUser

pytestmark = pytest.mark.asyncio


async def _seed_workspace_with_members(db_session, member_count: int):
    """A workspace owned by ``owner`` with ``member_count`` extra members."""
    suffix = uuid.uuid4().hex[:10]
    tenant_id = uuid.uuid4()

    owner = User(
        id=uuid.uuid4(),
        email=f"owner-{suffix}@vaeloom.test",
        display_name="Owner",
        password_hash="x",
        tenant_id=tenant_id,
        status="ACTIVE",
    )
    workspace = Workspace(id=uuid.uuid4(), user_id=owner.id, name=f"Workspace {suffix}")
    db_session.add_all([owner, workspace])
    await db_session.flush()

    members = []
    for i in range(member_count):
        member = User(
            id=uuid.uuid4(),
            email=f"member{i}-{suffix}@vaeloom.test",
            display_name=f"Member {i}",
            password_hash="x",
            tenant_id=tenant_id,
            status="ACTIVE",
        )
        db_session.add(member)
        await db_session.flush()
        db_session.add(
            WorkspaceUser(
                id=uuid.uuid4(),
                workspace_id=workspace.id,
                user_id=member.id,
                role="member",
            )
        )
        members.append(member)

    # The owner also holds an explicit membership row (A1 provisions one).
    db_session.add(
        WorkspaceUser(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            user_id=owner.id,
            role="owner",
        )
    )
    await db_session.commit()
    db_session.expunge_all()
    return workspace, owner, members


async def test_owner_keeps_access_when_the_workspace_has_a_second_member(db_session):
    workspace, owner, _members = await _seed_workspace_with_members(db_session, member_count=1)

    allowed = await check_user_workspace_access(
        db_session, str(workspace.id), str(owner.id), str(owner.tenant_id)
    )

    assert allowed is True


async def test_owner_keeps_access_when_the_workspace_has_several_members(db_session):
    workspace, owner, _members = await _seed_workspace_with_members(db_session, member_count=3)

    allowed = await check_user_workspace_access(
        db_session, str(workspace.id), str(owner.id), str(owner.tenant_id)
    )

    assert allowed is True


async def test_member_keeps_access_to_a_multi_member_workspace(db_session):
    workspace, owner, members = await _seed_workspace_with_members(db_session, member_count=2)
    member = members[0]

    allowed = await check_user_workspace_access(
        db_session, str(workspace.id), str(member.id), str(owner.tenant_id)
    )

    assert allowed is True


async def test_a_stranger_gets_no_access_to_a_multi_member_workspace(db_session):
    workspace, owner, _members = await _seed_workspace_with_members(db_session, member_count=2)
    stranger = User(
        id=uuid.uuid4(),
        email=f"stranger-{uuid.uuid4().hex[:8]}@vaeloom.test",
        display_name="Stranger",
        password_hash="x",
        tenant_id=owner.tenant_id,
        status="ACTIVE",
    )
    db_session.add(stranger)
    await db_session.commit()
    db_session.expunge_all()

    allowed = await check_user_workspace_access(
        db_session, str(workspace.id), str(stranger.id), str(owner.tenant_id)
    )

    assert allowed is False
