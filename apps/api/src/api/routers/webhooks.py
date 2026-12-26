import ipaddress
import uuid
from datetime import datetime
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..dependencies import get_current_user, get_tenant_id
from ..services.webhook_service import webhook_service
from ..utils.url_guard import DnsResolutionError, UrlBlockedError, _ip_is_allowed, is_blocked_host

router = APIRouter()


def _validate_webhook_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ValueError("Webhook URL must use HTTPS")
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise ValueError("Webhook URL must include a hostname")
    if is_blocked_host(hostname):
        raise ValueError(f"Webhook URL cannot target blocked host: {hostname}")
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        return url
    if not _ip_is_allowed(hostname):
        raise ValueError("Webhook URL cannot target non-public IP addresses")
    return url


class WebhookCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    url: str = Field(..., max_length=2048)
    secret: str = Field(..., min_length=1, max_length=512)
    events: list[str] = Field(default=["*"])
    active: bool = True
    retry_count: int = Field(default=3, ge=0, le=10)
    timeout_ms: int = Field(default=5000, ge=100, le=30000)
    connector_id: uuid.UUID | None = None

    @field_validator("url")
    @classmethod
    def validate_url(cls, v: str) -> str:
        return _validate_webhook_url(v)


class WebhookUpdate(BaseModel):
    name: str | None = Field(None, max_length=255)
    url: str | None = Field(None, max_length=2048)
    secret: str | None = Field(None, max_length=512)
    events: list[str] | None = None
    active: bool | None = None
    retry_count: int | None = Field(None, ge=0, le=10)
    timeout_ms: int | None = Field(None, ge=100, le=30000)
    connector_id: uuid.UUID | None = None

    @field_validator("url")
    @classmethod
    def validate_url(cls, v: str | None) -> str | None:
        if v is not None:
            return _validate_webhook_url(v)
        return v


class WebhookResponse(BaseModel):
    id: uuid.UUID
    name: str
    url: str
    events: list[str]
    active: bool
    retry_count: int
    timeout_ms: int
    connector_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime
    model_config = {"from_attributes": True}


class WebhookDeliveryResponse(BaseModel):
    id: uuid.UUID
    webhook_id: uuid.UUID
    event_type: str
    status: str
    status_code: int | None
    response_body: str | None
    attempt: int
    max_attempts: int
    completed_at: datetime | None
    created_at: datetime
    model_config = {"from_attributes": True}


@router.post("", response_model=WebhookResponse, status_code=201)
async def create_webhook(
    dto: WebhookCreate,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        webhook = await webhook_service.create(
            tenant_id=tenant_id,
            name=dto.name,
            url=dto.url,
            secret=dto.secret,
            events=dto.events,
            db=db,
            connector_id=dto.connector_id,
        )
    except (UrlBlockedError, DnsResolutionError) as e:
        raise HTTPException(status_code=400, detail=f"SSRF policy violation: {e}")
    return WebhookResponse.model_validate(webhook)


@router.get("", response_model=dict)
async def list_webhooks(
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    webhooks = await webhook_service.list(tenant_id, db)
    return {
        "webhooks": [WebhookResponse.model_validate(w) for w in webhooks],
        "total": len(webhooks),
    }


@router.get("/{webhook_id}", response_model=WebhookResponse)
async def get_webhook(
    webhook_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    webhook = await webhook_service.get(webhook_id, tenant_id, db)
    if not webhook:
        raise HTTPException(status_code=404, detail="Webhook not found")
    return WebhookResponse.model_validate(webhook)


@router.put("/{webhook_id}", response_model=WebhookResponse)
async def update_webhook(
    webhook_id: uuid.UUID,
    dto: WebhookUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    updates = dict(dto.model_dump(exclude_none=True).items())
    try:
        webhook = await webhook_service.update(webhook_id, tenant_id, updates, db)
    except (UrlBlockedError, DnsResolutionError) as e:
        raise HTTPException(status_code=400, detail=f"SSRF policy violation: {e}")
    if not webhook:
        raise HTTPException(status_code=404, detail="Webhook not found")
    return WebhookResponse.model_validate(webhook)


@router.delete("/{webhook_id}", status_code=204)
async def delete_webhook(
    webhook_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    deleted = await webhook_service.delete(webhook_id, tenant_id, db)
    if not deleted:
        raise HTTPException(status_code=404, detail="Webhook not found")


@router.post("/test/{webhook_id}")
async def test_webhook(
    webhook_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    webhook = await webhook_service.get(webhook_id, tenant_id, db)
    if not webhook:
        raise HTTPException(status_code=404, detail="Webhook not found")
    deliveries = await webhook_service.dispatch("test.ping", {"message": "Test webhook ping"}, tenant_id, db)
    return {"status": "fired", "delivery_count": len(deliveries)}


@router.get("/{webhook_id}/deliveries", response_model=dict)
async def list_webhook_deliveries(
    webhook_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    webhook = await webhook_service.get(webhook_id, tenant_id, db)
    if not webhook:
        raise HTTPException(status_code=404, detail="Webhook not found")
    deliveries = await webhook_service.list_deliveries(webhook_id, db)
    return {
        "deliveries": [WebhookDeliveryResponse.model_validate(d) for d in deliveries],
        "total": len(deliveries),
    }
