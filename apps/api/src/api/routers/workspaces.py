import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..dependencies import get_current_user, require_workspace_role
from ..schemas.workspace import CreateWorkspaceRequest, UpdateWorkspaceRequest, WorkspaceResponse
from ..services.workspace_invitation_service import workspace_invitation_service
from ..services.workspace_service import workspace_service

router = APIRouter()


@router.post("", response_model=WorkspaceResponse, status_code=201)
async def create_workspace(dto: CreateWorkspaceRequest, db: AsyncSession = Depends(get_db), current_user: dict = Depends(get_current_user)):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub")
    return await workspace_service.create(user_id=user_id, name=dto.name, db=db)


@router.get("", response_model=list[WorkspaceResponse])
async def list_workspaces(
    response: Response,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub")
    workspaces, total = await workspace_service.list_and_count_for_user(
        user_id=user_id, db=db, limit=limit, offset=offset
    )
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Limit"] = str(limit)
    response.headers["X-Offset"] = str(offset)
    return workspaces


@router.get("/{workspace_id}", response_model=WorkspaceResponse)
async def get_workspace(workspace_id: str, db: AsyncSession = Depends(get_db), current_user: dict = Depends(get_current_user)):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub")
    workspace = await workspace_service.find_by_id(workspace_id=workspace_id, user_id=user_id, db=db)
    if not workspace:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return workspace


@router.patch("/{workspace_id}", response_model=WorkspaceResponse)
async def update_workspace(workspace_id: str, dto: UpdateWorkspaceRequest, db: AsyncSession = Depends(get_db), current_user: dict = Depends(get_current_user)):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub")
    workspace = await workspace_service.update(
        workspace_id=workspace_id,
        user_id=user_id,
        data=dto.model_dump(exclude_unset=True),
        db=db,
    )
    if not workspace:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return workspace


@router.delete("/{workspace_id}", status_code=204)
async def delete_workspace(workspace_id: str, db: AsyncSession = Depends(get_db), current_user: dict = Depends(get_current_user)):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub")
    deleted = await workspace_service.delete(workspace_id=workspace_id, user_id=user_id, db=db)
    if not deleted:
        raise HTTPException(status_code=404, detail="Workspace not found")


@router.get("/{workspace_id}/agents")
async def list_workspace_agents(
    workspace_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub")
    ws = await workspace_service.find_by_id(workspace_id=workspace_id, user_id=user_id, db=db)
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found or access denied")
    from ..models.schema import Agent
    from ..schemas.agent import AgentResponse
    result = await db.execute(
        select(Agent).where(Agent.workspace_id == uuid.UUID(workspace_id))
    )
    agents = result.scalars().all()
    return [AgentResponse.model_validate(a) for a in agents]


@router.get("/{workspace_id}/memories")
async def list_workspace_memories(
    workspace_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub")
    ws = await workspace_service.find_by_id(workspace_id=workspace_id, user_id=user_id, db=db)
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found or access denied")
    from ..models.schema import Memory
    from ..schemas.memory import MemoryResponse
    result = await db.execute(
        select(Memory).where(Memory.workspace_id == uuid.UUID(workspace_id))
    )
    memories = result.scalars().all()
    return [MemoryResponse.model_validate(m) for m in memories]


@router.get("/{workspace_id}/connectors")
async def list_workspace_connectors(
    workspace_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub")
    ws = await workspace_service.find_by_id(workspace_id=workspace_id, user_id=user_id, db=db)
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found or access denied")
    from ..models.schema import Connector
    from ..schemas.connector import ConnectorResponse
    from ..services.connector_ext_service import connector_ext_service
    result = await db.execute(
        select(Connector).where(Connector.workspace_id == uuid.UUID(workspace_id))
    )
    connectors = result.scalars().all()
    res = []
    for c in connectors:
        resp = ConnectorResponse.model_validate(c)
        if resp.config:
            resp.config = connector_ext_service.mask_sensitive_config(resp.config, c.type)
        res.append(resp)
    return res


@router.get("/{workspace_id}/document-actions")
async def list_workspace_document_actions(
    workspace_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub")
    ws = await workspace_service.find_by_id(workspace_id=workspace_id, user_id=user_id, db=db)
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found or access denied")
    from ..models.schema import DocumentAction
    from ..schemas.document import DocumentActionListResponse, DocumentActionResponse
    ws_id = uuid.UUID(workspace_id)
    actions = (
        await db.execute(
            select(DocumentAction)
            .where(DocumentAction.workspace_id == ws_id)
            .order_by(DocumentAction.created_at.desc())
            .limit(100)
        )
    ).scalars().all()
    # The row cap above is a display cap; reporting len(actions) would tell a client
    # holding 100 rows of 3,000 that it had seen them all.
    total = (
        await db.execute(
            select(func.count(DocumentAction.id)).where(DocumentAction.workspace_id == ws_id)
        )
    ).scalar_one()
    return DocumentActionListResponse(
        actions=[DocumentActionResponse.model_validate(a) for a in actions],
        total=total,
    )


@router.get("/{workspace_id}/agent-actions")
async def list_workspace_agent_actions(
    workspace_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub")
    ws = await workspace_service.find_by_id(workspace_id=workspace_id, user_id=user_id, db=db)
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found or access denied")
    from sqlalchemy import desc

    from ..models.schema import AgentAction
    result = await db.execute(
        select(AgentAction)
        .where(AgentAction.workspace_id == uuid.UUID(workspace_id))
        .order_by(desc(AgentAction.created_at))
        .limit(100)
    )
    actions = result.scalars().all()
    return [
        {
            "id": str(a.id),
            "workspaceId": str(a.workspace_id),
            "agentName": a.agent_name,
            "actionType": a.action_type,
            "inputRef": a.input_ref,
            "outputRef": a.output_ref,
            "status": a.status,
            "error": a.error,
            "durationMs": a.duration_ms,
            "approvalRequestId": str(a.approval_request_id) if a.approval_request_id else None,
            "createdAt": a.created_at.isoformat() if a.created_at else None,
        }
        for a in actions
    ]


class InviteMemberRequest(BaseModel):
    email: str
    role: str = "member"


@router.post("/{workspace_id}/invitations", status_code=202)
async def create_workspace_invitation(
    dto: InviteMemberRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    authorized_workspace_id: str = Depends(require_workspace_role("admin")),
):
    """Record a tenant-scoped invitation and attempt delivery.

    Every non-error outcome is 202: the invitation row is durable whether or
    not the email provider accepted the message. ``delivery`` is ``"sent"``
    only for a real provider acceptance; simulation and failure are
    ``"pending"`` and are never reported as success.
    """
    caller_id = current_user.get("sub") or current_user.get("id")
    tenant_id = getattr(request.state, "tenant_id", None) or current_user.get("tenant_id")

    invitation, _raw_token, delivery = await workspace_invitation_service.create_invitation(
        db,
        workspace_id=authorized_workspace_id,
        tenant_id=tenant_id,
        caller_id=str(caller_id),
        email=dto.email,
        role=dto.role,
    )
    return {
        "status": "recorded",
        "delivery": delivery,
        "invitation_id": str(invitation.id),
        "workspace_id": str(invitation.workspace_id),
        "email": invitation.email,
        "role": invitation.role,
        "expires_at": invitation.expires_at.isoformat() if invitation.expires_at else None,
    }


@router.post(
    "/{workspace_id}/invites",
    status_code=202,
    deprecated=True,
    include_in_schema=True,
)
async def create_workspace_invitation_legacy(
    dto: InviteMemberRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    authorized_workspace_id: str = Depends(require_workspace_role("admin")),
):
    """Deprecated alias for ``POST /{workspace_id}/invitations``.

    The old ``/invites`` path inserted a ``WorkspaceUser`` row directly for
    any account with a matching email -- across tenants -- swallowed every
    error, and answered ``201 {"status": "invited"}`` without recording
    anything. A2 replaced that behaviour; this alias keeps the *path* alive
    so an existing client gets a real invitation rather than a 404, but it
    now carries the same tenant-scoped semantics and the same 202 envelope
    as the canonical route.

    The status code and the body shape changed on purpose: 201 ``"invited"``
    promised a membership that was never created.
    """
    return await create_workspace_invitation(
        dto,
        request,
        db,
        current_user,
        authorized_workspace_id,
    )


@router.get("/{workspace_id}/invitations")
async def list_workspace_invitations(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    authorized_workspace_id: str = Depends(require_workspace_role("admin")),
):
    """List invitations for one workspace in the caller's tenant."""
    tenant_id = getattr(request.state, "tenant_id", None) or current_user.get("tenant_id")
    items = await workspace_invitation_service.list_invitations(
        db, workspace_id=authorized_workspace_id, tenant_id=tenant_id
    )
    return {"items": items, "total": len(items)}


@router.delete("/{workspace_id}/invitations/{invitation_id}")
async def revoke_workspace_invitation(
    invitation_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    authorized_workspace_id: str = Depends(require_workspace_role("admin")),
):
    """Revoke a pending invitation. Only pending rows can be revoked."""
    caller_id = current_user.get("sub") or current_user.get("id")
    tenant_id = getattr(request.state, "tenant_id", None) or current_user.get("tenant_id")
    return await workspace_invitation_service.revoke_invitation(
        db,
        workspace_id=authorized_workspace_id,
        invitation_id=invitation_id,
        tenant_id=tenant_id,
        caller_id=str(caller_id),
    )


@router.post("/invitations/{token}/accept")
async def accept_workspace_invitation(
    token: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Accept an invitation addressed to the authenticated account.

    Same-tenant only by default. A cross-tenant account must sign up through
    the invitation token instead; acceptance here never moves an account
    between tenants.
    """
    caller_id = current_user.get("sub") or current_user.get("id")
    return await workspace_invitation_service.accept_invitation(
        db, token=token, user_id=str(caller_id)
    )


@router.post("/invitations/{token}/decline")
async def decline_workspace_invitation(
    token: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Decline an invitation addressed to the authenticated account."""
    caller_id = current_user.get("sub") or current_user.get("id")
    return await workspace_invitation_service.decline_invitation(
        db, token=token, user_id=str(caller_id)
    )
