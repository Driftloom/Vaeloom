import uuid
from datetime import UTC

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..dependencies import get_current_user
from ..schemas.provider_key import (
    ALLOWED_PROVIDERS,
    EffectiveKeyResponse,
    ProviderKeyCreate,
    ProviderKeyListResponse,
    ProviderKeyResponse,
    ProviderKeyUpdate,
    ValidateKeyResponse,
)
from ..services.model_discovery_service import invalidate_model_discovery_cache
from ..services.provider_key_service import (
    normalize_custom_models,
    provider_key_service,
    validate_provider_base_url,
)

router = APIRouter()


@router.get("", response_model=ProviderKeyListResponse)
async def list_provider_keys(
    workspace_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub") or current_user.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")
    keys = await provider_key_service.list_for_user(db, user_id, workspace_id)
    return ProviderKeyListResponse(
        keys=[ProviderKeyResponse.model_validate(k) for k in keys],
        total=len(keys),
    )


@router.get("/effective", response_model=EffectiveKeyResponse)
async def get_effective_key(
    provider: str = Query(..., min_length=1),
    workspace_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub") or current_user.get("user_id")
    provider = provider.strip().lower()
    if provider not in ALLOWED_PROVIDERS:
        raise HTTPException(status_code=400, detail=f"Unsupported provider '{provider}'")
    effective = await provider_key_service.resolve_effective(db, user_id, provider, workspace_id)
    return EffectiveKeyResponse(
        provider=provider,
        has_custom_key=effective["source"] in ("workspace", "user"),
        source=effective["source"],
        key_hint=effective["hint"],
        is_valid=effective["is_valid"],
        last_validated_at=effective["last_validated_at"],
        base_url=effective.get("base_url"),
        custom_models=effective.get("custom_models"),
    )


@router.post("", response_model=ProviderKeyResponse, status_code=201)
async def create_provider_key(
    dto: ProviderKeyCreate,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub") or current_user.get("user_id")
    provider = dto.provider.strip().lower()
    if provider not in ALLOWED_PROVIDERS:
        raise HTTPException(status_code=400, detail=f"Unsupported provider '{provider}'")
    if not dto.api_key or len(dto.api_key.strip()) < 8:
        raise HTTPException(status_code=400, detail="API key too short")

    # Validate workspace ownership if provided
    ws_id = str(dto.workspace_id) if dto.workspace_id else None
    if ws_id:
        from sqlalchemy import select

        from ..models.schema import Workspace
        result = await db.execute(select(Workspace).where(Workspace.id == uuid.UUID(ws_id), Workspace.user_id == uuid.UUID(user_id)))
        if not result.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="Workspace not found or not owned by user")

    try:
        row = await provider_key_service.upsert(
            db,
            user_id,
            provider,
            dto.api_key.strip(),
            ws_id,
            base_url=dto.base_url,
            custom_models=dto.custom_models,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    invalidate_model_discovery_cache(provider)
    return ProviderKeyResponse.model_validate(row)


@router.delete("/{key_id}", status_code=204)
async def delete_provider_key(
    key_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub") or current_user.get("user_id")
    ok = await provider_key_service.delete(db, key_id, user_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Provider key not found")
    invalidate_model_discovery_cache()
    return None


@router.post("/{key_id}/validate", response_model=ValidateKeyResponse)
async def validate_provider_key(
    key_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub") or current_user.get("user_id")
    row = await provider_key_service.get_by_id(db, key_id, user_id)
    if not row:
        raise HTTPException(status_code=404, detail="Provider key not found")
    is_valid, msg, latency = await provider_key_service.validate(db, row)
    invalidate_model_discovery_cache(row.provider)
    return ValidateKeyResponse(is_valid=is_valid, provider=row.provider, message=msg, latency_ms=latency)


@router.patch("/{key_id}", response_model=ProviderKeyResponse)
async def update_provider_key(
    key_id: uuid.UUID,
    body: ProviderKeyUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub") or current_user.get("user_id")
    row = await provider_key_service.get_by_id(db, key_id, user_id)
    if not row:
        raise HTTPException(status_code=404, detail="Provider key not found")

    if body.is_active is None and body.api_key is None and body.base_url is None and body.custom_models is None:
        raise HTTPException(status_code=400, detail="No updatable field provided (api_key, is_active, base_url, or custom_models)")

    if body.is_active is not None:
        row.is_active = body.is_active

    if body.api_key:
        raw = body.api_key.strip()
        hint = f"...{raw[-4:]}" if len(raw) >= 4 else "...****"
        prefix = raw[:7] if len(raw) >= 7 else raw[:3]
        from ..services.encryption import encrypt_value
        row.encrypted_key = encrypt_value(raw)
        row.key_hint = hint
        row.key_prefix = prefix
        row.is_valid = None
        row.validation_error = None

    if body.base_url is not None:
        try:
            row.base_url = validate_provider_base_url(body.base_url, provider=row.provider)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        if row.provider == "custom" and not row.base_url:
            raise HTTPException(status_code=400, detail="Custom provider requires a non-empty base_url")
        row.is_valid = None
        row.validation_error = None

    if body.custom_models is not None:
        row.custom_models = normalize_custom_models(body.custom_models)

    from datetime import datetime
    row.updated_at = datetime.now(UTC)
    await db.flush()
    await db.refresh(row)
    invalidate_model_discovery_cache(row.provider)
    return ProviderKeyResponse.model_validate(row)
