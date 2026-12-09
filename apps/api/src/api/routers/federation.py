"""
PIOS Peer-to-Peer Agent Federation API Router.
Exposes endpoints for cryptographically-gated agent delegation across workspaces.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..dependencies import get_current_user
from ..services.agent_federation_service import (
    FederationDispatchRequest,
    FederationDispatchResponse,
    agent_federation_service,
)
from ..workspace_access import authorize_workspace

router = APIRouter()


@router.post("/dispatch", response_model=FederationDispatchResponse)
async def dispatch_federation(
    body: FederationDispatchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> FederationDispatchResponse:
    """Dispatches a task to a federated peer agent guarded by W3C capability credentials."""
    user_id = uuid.UUID(current_user["sub"])
    await authorize_workspace(db, body.caller_workspace_id, user_id)

    return await agent_federation_service.dispatch_federated_task(
        db=db,
        dispatch=body,
    )
