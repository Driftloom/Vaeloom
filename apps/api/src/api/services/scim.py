import os
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..dependencies import require_role
from ..errors import ApiError
from ..models.schema import Tenant, User


def _get_scim_token() -> str:
    return os.environ.get("SCIM_TOKEN", "")


def _get_scim_tenant_id() -> str:
    """Tenant a legacy global SCIM token is bound to.

    A global token with no binding would authenticate SCIM writes with
    ``tenant_id=None``, which every query treats as "all tenants". That is a
    cross-tenant write credential, so the fallback is disabled unless this is
    set explicitly.
    """
    return os.environ.get("SCIM_TENANT_ID", "").strip()

SCHEMAS_USER = "urn:ietf:params:scim:schemas:core:2.0:User"
SCHEMAS_GROUP = "urn:ietf:params:scim:schemas:core:2.0:Group"
SCHEMAS_LIST_RESPONSE = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
SCHEMAS_ERROR = "urn:ietf:params:scim:api:messages:2.0:Error"


class SCIMName(BaseModel):
    formatted: str | None = None
    familyName: str | None = None
    givenName: str | None = None


class SCIMMultiValuedAttribute(BaseModel):
    value: str
    type: str | None = None
    primary: bool | None = None


class SCIMUserRequest(BaseModel):
    schemas: list[str] = [SCHEMAS_USER]
    userName: str
    name: SCIMName | None = None
    emails: list[SCIMMultiValuedAttribute] | None = None
    active: bool = True
    groups: list[SCIMMultiValuedAttribute] | None = None
    externalId: str | None = None


class SCIMGroupRequest(BaseModel):
    schemas: list[str] = [SCHEMAS_GROUP]
    displayName: str
    members: list[SCIMMultiValuedAttribute] | None = None


class SCIMPatchOp(BaseModel):
    schemas: list[str] = ["urn:ietf:params:scim:api:messages:2.0:PatchOp"]
    Operations: list[dict[str, Any]] = []


router = APIRouter()


class ScimError(HTTPException):
    """RFC 7644 §3.12 error response.

    ``detail`` carries the complete wire body so the registered handler can
    return it verbatim as ``application/scim+json``. SCIM clients must never
    receive the product envelope from ``middleware/exception_handler.py``.
    """

    def __init__(self, status_code: int, detail: str, scim_type: str | None = None):
        body: dict[str, Any] = {
            "schemas": [SCHEMAS_ERROR],
            "detail": detail,
            "status": str(status_code),
        }
        if scim_type:
            body["scimType"] = scim_type
        super().__init__(status_code=status_code, detail=body)
        self.scim_type = scim_type


async def scim_exception_handler(request: Request, exc: ScimError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=exc.detail,
        media_type="application/scim+json",
    )


async def verify_scim_token(
    authorization: str | None = Header(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if not authorization:
        raise ScimError(401, "Missing Authorization header")
    token = authorization.removeprefix("Bearer ").strip()

    # 1. Check per-tenant SCIM tokens (SHA-256 hashed)
    import hashlib
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    from ..models.schema import TenantScimToken
    res = await db.execute(
        select(TenantScimToken).where(
            TenantScimToken.token_hash == token_hash,
            TenantScimToken.revoked.is_(False),
        )
    )
    scim_token_rec = res.scalar_one_or_none()
    if scim_token_rec:
        return {"tenant_id": str(scim_token_rec.tenant_id)}

    # 2. Fallback to global SCIM_TOKEN, but only when it is bound to a tenant.
    global_scim = _get_scim_token()
    if global_scim and token == global_scim:
        bound_tenant = _get_scim_tenant_id()
        if not bound_tenant:
            raise ScimError(401, "Global SCIM token is not bound to a tenant")
        return {"tenant_id": bound_tenant}

    raise ScimError(401, "Invalid SCIM token")


def _scim_user_response(user: User) -> dict:
    return {
        "schemas": [SCHEMAS_USER],
        "id": str(user.id),
        "userName": user.email,
        "name": {"formatted": user.display_name, "familyName": None, "givenName": None},
        "emails": [{"value": user.email, "type": "work", "primary": True}],
        "active": user.status == "ACTIVE",
        "meta": {
            "resourceType": "User",
            "created": user.created_at.isoformat() if user.created_at else None,
            "lastModified": user.updated_at.isoformat() if user.updated_at else None,
        },
    }


@router.post("/tokens", status_code=201)
async def create_tenant_scim_token(
    request: Request,
    tenant_id: uuid.UUID | None = Query(
        None,
        description=(
            "Deprecated. When supplied it must equal the caller's tenant; the "
            "tenant is always derived from the authenticated context."
        ),
    ),
    name: str = Query("SCIM Token"),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Mint a SCIM bearer token for the caller's own tenant (A0.4).

    This endpoint sits under the public ``/scim`` prefix but is a tenant-admin
    operation: the auth middleware no longer exempts it (see
    ``PUBLIC_PREFIX_EXCEPTIONS``), and the tenant is taken from the
    authenticated context, never from the query string.
    """
    caller_tenant = getattr(request.state, "tenant_id", None) or current_user.get("tenant_id")
    if not caller_tenant:
        raise ApiError("scim_token_forbidden", "Caller has no tenant")

    try:
        caller_tenant_uuid = uuid.UUID(str(caller_tenant))
    except (TypeError, ValueError):
        raise ApiError("scim_token_forbidden", "Caller tenant is malformed") from None

    if tenant_id is not None and tenant_id != caller_tenant_uuid:
        raise ApiError(
            "scim_token_forbidden",
            "Cannot mint a SCIM token for another tenant",
        )

    if await db.get(Tenant, caller_tenant_uuid) is None:
        raise ApiError("tenant_not_found")

    import hashlib
    import secrets

    from ..models.schema import TenantScimToken
    raw_token = f"scim_{secrets.token_urlsafe(32)}"
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    scim_token = TenantScimToken(
        tenant_id=caller_tenant_uuid,
        token_hash=token_hash,
        name=name,
    )
    db.add(scim_token)
    await db.commit()
    return {
        "id": str(scim_token.id),
        "tenant_id": str(caller_tenant_uuid),
        "token": raw_token,
        "name": name,
    }


@router.post("/v2/Users", status_code=201)
async def create_scim_user(
    dto: SCIMUserRequest,
    db: AsyncSession = Depends(get_db),
    auth: dict = Depends(verify_scim_token),
):
    tenant_id = auth.get("tenant_id")
    query = select(User).where(User.email == dto.userName)
    if tenant_id:
        query = query.where(User.tenant_id == tenant_id)
    existing = await db.execute(query)
    if existing.scalar_one_or_none():
        raise ScimError(409, f"User '{dto.userName}' already exists", "uniqueness")

    display_name = dto.userName
    if dto.name and dto.name.formatted:
        display_name = dto.name.formatted

    user = User(
        email=dto.userName,
        display_name=display_name,
        status="ACTIVE" if dto.active else "INACTIVE",
        auth_provider="scim",
        tenant_id=tenant_id,
    )
    db.add(user)
    await db.flush()
    await db.refresh(user)
    return _scim_user_response(user)


@router.get("/v2/Users")
async def list_scim_users(
    filter: str | None = Query(None),
    startIndex: int = Query(1, ge=1),
    count: int = Query(100, ge=0, le=1000),
    db: AsyncSession = Depends(get_db),
    auth: dict = Depends(verify_scim_token),
):
    tenant_id = auth.get("tenant_id")
    query = select(User)
    if tenant_id:
        query = query.where(User.tenant_id == tenant_id)
    if filter and "userName" in filter and "eq" in filter:
        email = filter.split("eq")[-1].strip().strip('"').strip("'")
        query = query.where(User.email == email)
    query = query.offset(startIndex - 1).limit(count)
    result = await db.execute(query)
    users = result.scalars().all()
    total = len(users)

    return {
        "schemas": [SCHEMAS_LIST_RESPONSE],
        "totalResults": total,
        "startIndex": startIndex,
        "itemsPerPage": count,
        "Resources": [_scim_user_response(u) for u in users],
    }


@router.get("/v2/Users/{user_id}")
async def get_scim_user(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    auth: dict = Depends(verify_scim_token),
):
    tenant_id = auth.get("tenant_id")
    query = select(User).where(User.id == uuid.UUID(user_id))
    if tenant_id:
        query = query.where(User.tenant_id == tenant_id)
    result = await db.execute(query)
    user = result.scalar_one_or_none()
    if not user:
        raise ScimError(404, "User not found", "notFound")
    return _scim_user_response(user)


@router.put("/v2/Users/{user_id}")
async def update_scim_user(
    user_id: str,
    dto: SCIMUserRequest,
    db: AsyncSession = Depends(get_db),
    auth: dict = Depends(verify_scim_token),
):
    tenant_id = auth.get("tenant_id")
    query = select(User).where(User.id == uuid.UUID(user_id))
    if tenant_id:
        query = query.where(User.tenant_id == tenant_id)
    result = await db.execute(query)
    user = result.scalar_one_or_none()
    if not user:
        raise ScimError(404, "User not found", "notFound")

    display_name = dto.userName
    if dto.name and dto.name.formatted:
        display_name = dto.name.formatted

    user.email = dto.userName
    user.display_name = display_name
    user.status = "ACTIVE" if dto.active else "INACTIVE"
    db.add(user)
    await db.flush()
    await db.refresh(user)
    return _scim_user_response(user)


@router.patch("/v2/Users/{user_id}")
async def patch_scim_user(
    user_id: str,
    dto: SCIMPatchOp,
    db: AsyncSession = Depends(get_db),
    auth: dict = Depends(verify_scim_token),
):
    tenant_id = auth.get("tenant_id")
    query = select(User).where(User.id == uuid.UUID(user_id))
    if tenant_id:
        query = query.where(User.tenant_id == tenant_id)
    result = await db.execute(query)
    user = result.scalar_one_or_none()
    if not user:
        raise ScimError(404, "User not found", "notFound")

    for op in dto.Operations:
        op_type = op.get("op", "").lower()
        path = op.get("path", "")
        value = op.get("value")

        if op_type == "replace":
            if path == "active" or (not path and isinstance(value, dict) and "active" in value):
                active = value if isinstance(value, bool) else value.get("active", user.status == "ACTIVE")
                user.status = "ACTIVE" if active else "INACTIVE"
            if path == "userName" or (not path and isinstance(value, dict) and "userName" in value):
                new_email = value if isinstance(value, str) else value.get("userName", user.email)
                user.email = new_email
            if path == "name.formatted" or (not path and isinstance(value, dict) and "name" in value):
                name_data = value.get("name", {})
                if isinstance(name_data, dict) and name_data.get("formatted"):
                    user.display_name = name_data["formatted"]
        elif op_type == "replace" and path == "active":
            user.status = "ACTIVE" if value else "INACTIVE"

    db.add(user)
    await db.flush()
    await db.refresh(user)
    return _scim_user_response(user)


@router.delete("/v2/Users/{user_id}", status_code=204)
async def delete_scim_user(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    auth: dict = Depends(verify_scim_token),
):
    tenant_id = auth.get("tenant_id")
    query = select(User).where(User.id == uuid.UUID(user_id))
    if tenant_id:
        query = query.where(User.tenant_id == tenant_id)
    result = await db.execute(query)
    user = result.scalar_one_or_none()
    if not user:
        raise ScimError(404, "User not found", "notFound")
    user.status = "INACTIVE"
    db.add(user)

