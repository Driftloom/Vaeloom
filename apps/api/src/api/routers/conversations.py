from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..dependencies import get_current_user, get_tenant_id
from ..middleware.rate_limit import rate_limit
from ..schemas.conversation import (
    ConversationCreate,
    ConversationListItem,
    ConversationResponse,
    ConversationUpdate,
    ConversationWithMessages,
    MessageCreate,
    MessageResponse,
)
from ..workspace_access import authorize_workspace, caller_id

# Mounted at `/api/v1/workspaces/{workspace_id}/conversations`, NOT at the bare
# `/api/v1/workspaces` prefix the workspaces router uses. workspaces.router
# already owns `""` and `/{workspace_id}` for GET/POST/PATCH/DELETE, so a second
# router on that prefix would collide head-on — FastAPI matches in registration
# order, so every conversation route would resolve to the workspace route instead.
# Anchoring workspace_id in the include-time prefix keeps the public paths exactly
# as contracted while leaving no template collision: the same shape
# applications.router already uses for /applications.
router = APIRouter()


def _uuid_pair(workspace_id: str, conversation_id: str) -> tuple:
    """Parse both path UUIDs; a malformed one is a 400.

    The workspace id is already parsed by the canonical guard before this
    runs (``authorize_workspace`` answers 404 for an id that cannot name a
    workspace), so by the time this is reached a malformed value here is the
    *conversation* id -- a malformed request parameter, which is a 400.
    """
    import uuid as _uuid

    try:
        return _uuid.UUID(str(workspace_id)), _uuid.UUID(str(conversation_id))
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid ID format")


@router.get("", response_model=dict)
async def list_conversations(
    workspace_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    limit: int | None = Query(default=None, ge=1, le=100, description="Standard pagination page size (wins over page/page_size)"),
    offset: int | None = Query(default=None, ge=0, description="Standard pagination rows to skip"),
    search: str | None = Query(default=None, description="Case-insensitive substring match on title"),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await authorize_workspace(db, workspace_id, caller_id(current_user))

    from ..services.conversation_service import conversation_service
    from ..utils.pagination import resolve_page_params

    page, page_size = resolve_page_params(page, page_size, limit, offset)
    rows, total = await conversation_service.list_conversations(
        db=db,
        workspace_id=workspace_id,
        page=page,
        page_size=page_size,
        search=search,
    )
    return {
        "conversations": [ConversationListItem.model_validate(c).model_copy(update={"message_count": count}) for c, count in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("", response_model=ConversationResponse, status_code=201)
async def create_conversation(
    workspace_id: str,
    dto: ConversationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await authorize_workspace(db, workspace_id, caller_id(current_user))

    from ..services.conversation_service import conversation_service

    conversation = await conversation_service.create_conversation(
        db=db, workspace_id=workspace_id, dto=dto, tenant_id=tenant_id,
    )
    return ConversationResponse.model_validate(conversation).model_copy(update={"message_count": 0})


@router.get("/{conversation_id}", response_model=ConversationWithMessages)
async def get_conversation(
    workspace_id: str,
    conversation_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await authorize_workspace(db, workspace_id, caller_id(current_user))

    from ..services.conversation_service import conversation_service

    ws_uuid, conv_uuid = _uuid_pair(workspace_id, conversation_id)
    conversation = await conversation_service.get_conversation(db, ws_uuid, conv_uuid)
    messages = await conversation_service.list_messages(db, conv_uuid)
    # Built from an explicit dict rather than model_validate(conversation): the
    # `messages` relationship is lazy, and from_attributes would trigger a sync
    # IO read outside greenlet context.
    return ConversationWithMessages(
        id=conversation.id,
        workspace_id=conversation.workspace_id,
        title=conversation.title,
        agent_name=conversation.agent_name,
        message_count=len(messages),
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        messages=[MessageResponse.model_validate(m) for m in messages],
    )


@router.patch("/{conversation_id}", response_model=ConversationResponse)
async def update_conversation(
    workspace_id: str,
    conversation_id: str,
    dto: ConversationUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await authorize_workspace(db, workspace_id, caller_id(current_user))

    from ..services.conversation_service import conversation_service

    ws_uuid, conv_uuid = _uuid_pair(workspace_id, conversation_id)
    conversation = await conversation_service.update_conversation(
        db=db, workspace_id=ws_uuid, conversation_id=conv_uuid, dto=dto,
    )
    messages = await conversation_service.list_messages(db, conv_uuid)
    return ConversationResponse.model_validate(conversation).model_copy(update={"message_count": len(messages)})


@router.delete("/{conversation_id}", status_code=204)
async def delete_conversation(
    workspace_id: str,
    conversation_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await authorize_workspace(db, workspace_id, caller_id(current_user))

    from ..services.conversation_service import conversation_service

    ws_uuid, conv_uuid = _uuid_pair(workspace_id, conversation_id)
    await conversation_service.delete_conversation(db=db, workspace_id=ws_uuid, conversation_id=conv_uuid)
    return Response(status_code=204)


@router.post(
    "/{conversation_id}/messages",
    response_model=MessageResponse,
    status_code=201,
    responses={200: {"model": MessageResponse, "description": "Duplicate client_id — the stored row is returned unchanged"}},
)
@rate_limit(max_requests=120, window_seconds=60)
async def create_message(
    workspace_id: str,
    conversation_id: str,
    dto: MessageCreate,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    """Persist one turn.

    A repeated `client_id` returns the stored row with **200** rather than 201:
    the frontend retries writes and accepts either, but 201 would claim a new row
    was created when nothing was written.
    """
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await authorize_workspace(db, workspace_id, caller_id(current_user))

    from ..services.conversation_service import conversation_service

    ws_uuid, conv_uuid = _uuid_pair(workspace_id, conversation_id)
    message, created = await conversation_service.create_message(
        db=db, workspace_id=ws_uuid, conversation_id=conv_uuid, dto=dto, tenant_id=tenant_id,
    )
    if not created:
        return JSONResponse(
            status_code=200,
            content=MessageResponse.model_validate(message).model_dump(mode="json"),
        )
    return message


@router.delete("/{conversation_id}/messages", status_code=204)
async def clear_messages(
    workspace_id: str,
    conversation_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await authorize_workspace(db, workspace_id, caller_id(current_user))

    from ..services.conversation_service import conversation_service

    ws_uuid, conv_uuid = _uuid_pair(workspace_id, conversation_id)
    await conversation_service.clear_messages(db=db, workspace_id=ws_uuid, conversation_id=conv_uuid)
    return Response(status_code=204)


@router.delete("/{conversation_id}/messages/{message_id}", status_code=204)
async def delete_message(
    workspace_id: str,
    conversation_id: str,
    message_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Delete a single message by UUID or client_id inside the conversation."""
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await authorize_workspace(db, workspace_id, caller_id(current_user))

    from ..services.conversation_service import conversation_service

    ws_uuid, conv_uuid = _uuid_pair(workspace_id, conversation_id)
    await conversation_service.delete_message(
        db=db,
        workspace_id=ws_uuid,
        conversation_id=conv_uuid,
        message_id=message_id,
    )
    return Response(status_code=204)


@router.post(
    "/{conversation_id}/messages/{message_id}/pin-memory",
    status_code=201,
)
async def pin_message_to_memory(
    workspace_id: str,
    conversation_id: str,
    message_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    """Pin a chat message turn into the workspace Memory vault for durable grounding."""
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await authorize_workspace(db, workspace_id, caller_id(current_user))

    import uuid as _uuid

    from sqlalchemy import select as _sel

    from ..models.schema import ChatMessage
    from ..schemas.memory import MemoryCreate, MemoryResponse
    from ..services.memory_service import memory_service

    ws_uuid, conv_uuid = _uuid_pair(workspace_id, conversation_id)
    try:
        msg_uuid = _uuid.UUID(str(message_id))
        stmt = _sel(ChatMessage).where(ChatMessage.id == msg_uuid, ChatMessage.conversation_id == conv_uuid)
    except (ValueError, TypeError):
        # Accept the client-assigned message id (e.g. "m_3_674c8ea1") inside the same conversation
        stmt = _sel(ChatMessage).where(
            ChatMessage.client_id == str(message_id),
            ChatMessage.conversation_id == conv_uuid,
        )
    res = await db.execute(stmt)
    msg = res.scalar_one_or_none()
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")

    user_id = current_user.get("sub") or current_user.get("user_id") if current_user else None
    snippet = (msg.text or "").strip()
    title = f"Pinned ({msg.role}): {snippet[:48]}..." if len(snippet) > 48 else f"Pinned ({msg.role}): {snippet}"

    dto = MemoryCreate(
        type="knowledge",
        domain="chat",
        title=title,
        summary=snippet[:240],
        content=snippet,
        workspace_id=ws_uuid,
        source_type="chat_message",
        source_uri=f"workspaces/{workspace_id}/conversations/{conversation_id}/messages/{message_id}",
        source_label=f"Conversation turn by {msg.role}",
        metadata={
            "pinned_from_chat": True,
            "message_id": str(msg.id),
            "conversation_id": str(conv_uuid),
            "role": msg.role,
            "agent_name": msg.agent_name,
        },
    )

    mem = await memory_service.create_memory(
        db=db,
        dto=dto,
        tenant_id=tenant_id,
        user_id=str(user_id) if user_id else None,
        workspace_id=ws_uuid,
    )
    return MemoryResponse.model_validate(mem)


@router.post(
    "/{conversation_id}/compact",
    status_code=200,
)
async def compact_conversation_history(
    workspace_id: str,
    conversation_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Compact older turns of the conversation into an episodic summary while preserving recent turns."""
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await authorize_workspace(db, workspace_id, caller_id(current_user))

    from ..orchestrator.compactor import compact_conversation

    res = await compact_conversation(db, workspace_id, conversation_id)
    if "error" in res:
        raise HTTPException(status_code=404, detail=res["error"])
    return res

