"""SAML JIT identity binding (A3).

The callback used to create ``User(email=..., auth_provider="saml")`` with no
tenant and no workspace. That produced an authenticated identity outside every
tenant boundary. This module resolves the tenant **before** creating anything:

1. The tenant comes from the IdP configuration (``tenant_id`` or
   ``tenant_slug``; environment fallback for the single-tenant local profile).
   No configuration is a hard 503 — there is no "default tenant" to guess.
2. The address domain must be listed on ``tenants.domain`` *and* the tenant must
   carry ``domain_verified_at``. Otherwise 403.
3. An existing account with the same address in another tenant is a hard 403
   ``identity_belongs_to_another_tenant``; linking on email alone would let one
   tenant's IdP take over another tenant's user.
4. A new identity gets ``tenant_id``, a default workspace and an ``owner``
   membership in that workspace, and an ``sso_jit_provisioned`` audit event.

Workspace/group mapping from IdP attributes is deliberately not guessed here;
Train B/C extends the mapping. The invariant this module owns is the tenant.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..errors import ApiError
from ..models.schema import Tenant, User, Workspace, WorkspaceUser
from ..services.audit_service import audit_service

#: Tenant lifecycle values that may authenticate. ``ACTIVE`` is the only one.
_ACTIVE = "ACTIVE"


@dataclass
class SamlIdentity:
    user: User
    tenant: Tenant
    workspace: Workspace | None
    created: bool


def _configured_tenant_reference(config: dict) -> tuple[str | None, str | None]:
    tenant_id = str(config.get("tenant_id") or os.environ.get("SAML_TENANT_ID") or "").strip()
    tenant_slug = str(
        config.get("tenant_slug") or os.environ.get("SAML_TENANT_SLUG") or ""
    ).strip()
    return tenant_id or None, tenant_slug or None


def _domains(tenant: Tenant) -> set[str]:
    raw = tenant.domain or ""
    return {part.strip().lower().lstrip("@") for part in raw.replace(";", ",").split(",") if part.strip()}


async def resolve_tenant(db: AsyncSession, config: dict, email: str) -> Tenant:
    """Resolve the tenant bound to this IdP and prove the email domain."""
    tenant_id, tenant_slug = _configured_tenant_reference(config)
    if not tenant_id and not tenant_slug:
        raise ApiError(
            "sso_not_provisioned",
            "SAML is not bound to a tenant (set tenant_id/tenant_slug on the SAML config)",
        )

    tenant: Tenant | None = None
    if tenant_id:
        try:
            tenant_uuid = uuid.UUID(tenant_id)
        except ValueError as exc:
            raise ApiError("sso_not_provisioned", "SAML tenant id is not a UUID") from exc
        # The tenant row sits behind RLS. ``p_tenants_select`` admits it only
        # when the session names it -- ``app.tenant_id`` (by id) or
        # ``app.lookup_slug`` (by slug). The slug branch below sets its
        # lookup GUC before reading; this branch has to do the equivalent,
        # or the read returns zero rows and a correctly configured IdP is
        # reported as "not provisioned".
        #
        # Setting the scope to the tenant the IdP is bound to is also the
        # right thing to do, not just the thing that makes the read work:
        # the rest of the callback belongs to that tenant.
        await db.execute(
            text("SELECT set_config('app.tenant_id', :tenant, true)"),
            {"tenant": str(tenant_uuid)},
        )
        tenant = await db.get(Tenant, tenant_uuid)
    else:
        await db.execute(
            text("SELECT set_config('app.lookup_slug', :slug, true)"),
            {"slug": tenant_slug},
        )
        tenant = (
            await db.execute(
                select(Tenant).where(func.lower(Tenant.slug) == tenant_slug.lower())
            )
        ).scalar_one_or_none()

    if tenant is None:
        raise ApiError("sso_not_provisioned", "SAML tenant is not provisioned")
    if (tenant.status or "").upper() != _ACTIVE:
        raise ApiError("tenant_suspended", "This tenant is not active")

    domain = email.rsplit("@", 1)[-1].strip().lower() if "@" in email else ""
    if not domain or domain not in _domains(tenant):
        raise ApiError(
            "sso_domain_not_verified",
            "The email domain is not verified for this tenant",
            details={"domain": domain},
        )
    if tenant.domain_verified_at is None:
        raise ApiError(
            "sso_domain_not_verified",
            "The email domain is not verified for this tenant",
            details={"domain": domain},
        )
    return tenant


async def resolve_identity(
    db: AsyncSession,
    *,
    config: dict,
    email: str,
    display_name: str | None,
) -> SamlIdentity:
    clean_email = (email or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        raise ApiError("bad_request", "SAML assertion did not carry a usable email")

    tenant = await resolve_tenant(db, config, clean_email)

    await db.execute(
        text("SELECT set_config('app.lookup_email', :email, true)"),
        {"email": clean_email},
    )
    existing = (
        await db.execute(select(User).where(func.lower(User.email) == clean_email))
    ).scalar_one_or_none()

    if existing is not None:
        if existing.tenant_id is None or str(existing.tenant_id) != str(tenant.id):
            raise ApiError(
                "identity_belongs_to_another_tenant",
                "This address belongs to another tenant and cannot be linked by SSO",
            )
        if (existing.status or "").upper() != _ACTIVE:
            raise ApiError("forbidden", "Account is not active")
        return SamlIdentity(user=existing, tenant=tenant, workspace=None, created=False)

    await db.execute(
        text("SELECT set_config('app.tenant_id', :tenant, true)"),
        {"tenant": str(tenant.id)},
    )
    user = User(
        email=clean_email,
        display_name=display_name or clean_email.split("@")[0],
        tenant_id=tenant.id,
        auth_provider="saml",
        email_verified=True,
        status="ACTIVE",
        failed_login_attempts=0,
        mfa_enabled=False,
        consent_version="2026-v1",
        consent_granted_at=datetime.now(UTC),
    )
    db.add(user)
    await db.flush()
    await db.execute(
        text("SELECT set_config('app.user_id', :user, true)"),
        {"user": str(user.id)},
    )

    workspace = Workspace(user_id=user.id, name=f"{user.display_name}'s Workspace")
    db.add(workspace)
    await db.flush()
    db.add(WorkspaceUser(workspace_id=workspace.id, user_id=user.id, role="owner"))
    await db.flush()

    await audit_service.record_event(
        actor_id=str(user.id),
        action="sso_jit_provisioned",
        resource="user",
        resource_id=str(user.id),
        tenant_id=str(tenant.id),
        metadata={
            "email": clean_email,
            "workspace_id": str(workspace.id),
            "idp": "saml",
        },
        db=db,
    )
    return SamlIdentity(user=user, tenant=tenant, workspace=workspace, created=True)
