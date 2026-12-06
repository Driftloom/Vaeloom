"""Tenant lifecycle status gate (A4).

A tenant is usable only while its status is ``ACTIVE``. The gate has to hold
for three different entry points, so it lives in one place:

* ``middleware/tenant.py`` — every authenticated request, so an access token
  minted before the suspension stops working immediately;
* ``auth_service.login`` — a suspended tenant cannot start a new session;
* ``auth_service.refresh_token`` — a token minted before the suspension cannot
  be exchanged for a new one.

The status row is read under the tenant's own RLS scope (``app.tenant_id``):
``p_tenants_select`` only admits the row when the caller names it, so the GUC
is bound before the read. Reading it any other way would return zero rows and
every request would look like an unknown tenant.

Suspension and restoration are admin actions (``admin_console``) and both write
an audit event, because "why did my tenant stop working" is the question the
audit log has to answer.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..errors import ApiError
from ..models.schema import Tenant

#: The only status that may serve traffic.
ACTIVE_STATUS = "ACTIVE"

#: Statuses a tenant can hold. Anything outside this set is refused.
KNOWN_STATUSES = frozenset({"ACTIVE", "SUSPENDED", "PENDING", "DELETING", "DELETED"})

#: The tenant-lifecycle endpoints are the one place a suspended tenant must
#: still be reachable: the gate would otherwise make a suspension permanent,
#: because the operator who needs to lift it is calling from inside their own
#: (suspended) tenant. They are platform-admin operations — behind
#: ``require_role("admin")``, not tenant-scoped traffic — and both write an
#: audit event, so skipping the gate here does not create an unlogged path.
ADMIN_TENANT_LIFECYCLE_SUFFIXES = ("/suspend", "/restore")


def is_tenant_lifecycle_admin_path(path: str) -> bool:
    """Whether the path is a tenant-lifecycle admin action."""
    if not path.startswith("/admin/tenants/"):
        return False
    return path.endswith(ADMIN_TENANT_LIFECYCLE_SUFFIXES)


def _normalize(status: str | None) -> str:
    return (status or "").strip().upper()


async def _bind_tenant_scope(db: AsyncSession, tenant_id: str) -> None:
    """Bind ``app.tenant_id`` so the RLS policy admits this tenant's row.

    Best-effort by design: on SQLite (and any engine without ``set_config``)
    there is no RLS, so the statement fails harmlessly. On PostgreSQL a
    failure here would hide the row, which the caller treats as "not active".
    """
    try:
        await db.execute(
            text("SELECT set_config('app.tenant_id', :tid, true)"),
            {"tid": str(tenant_id)},
        )
    except Exception:
        pass


@dataclass(frozen=True)
class TenantGateState:
    """What the request path needs to know about the caller's tenant.

    Read in one query: the status decides whether the tenant may serve traffic
    at all, and the plan/settings decide the tenant's rate-limit budget. Two
    queries per request would be two round trips for the same row.
    """

    status: str | None
    plan: str | None
    settings: dict | None


async def resolve_tenant_gate_state(
    db: AsyncSession, tenant_id: object | None
) -> TenantGateState:
    """Read the tenant's status, plan, and settings under the tenant scope."""
    if not tenant_id:
        return TenantGateState(status=None, plan=None, settings=None)
    try:
        tenant_uuid = uuid.UUID(str(tenant_id))
    except (ValueError, TypeError):
        return TenantGateState(status=None, plan=None, settings=None)

    await _bind_tenant_scope(db, str(tenant_uuid))
    row = (
        await db.execute(
            select(Tenant.status, Tenant.plan, Tenant.settings).where(
                Tenant.id == tenant_uuid
            )
        )
    ).one_or_none()
    if row is None:
        return TenantGateState(status=None, plan=None, settings=None)
    status, plan, settings = row
    return TenantGateState(
        status=status,
        plan=plan,
        settings=settings if isinstance(settings, dict) else None,
    )


async def resolve_tenant_status(db: AsyncSession, tenant_id: object | None) -> str | None:
    """Return the tenant's status, or ``None`` when it cannot be resolved."""
    return (await resolve_tenant_gate_state(db, tenant_id)).status


async def is_tenant_active(db: AsyncSession, tenant_id: object | None) -> bool:
    """Whether the tenant may serve traffic. Unknown tenant → not active."""
    if not tenant_id:
        # No tenant context: there is no tenant to suspend. The caller is
        # either pre-tenant (bootstrap) or the token predates tenancy.
        return True
    status = await resolve_tenant_status(db, tenant_id)
    return _normalize(status) == ACTIVE_STATUS


async def assert_tenant_active(
    db: AsyncSession,
    tenant_id: object | None,
    *,
    reason: str | None = None,
) -> None:
    """Raise ``403 tenant_suspended`` unless the tenant is ACTIVE.

    A tenant that cannot be resolved counts as not active: a session for a
    tenant that no longer exists must not keep serving rows.
    """
    if not tenant_id:
        return
    status = await resolve_tenant_status(db, tenant_id)
    if _normalize(status) == ACTIVE_STATUS:
        return
    details: dict[str, object] = {"tenant_id": str(tenant_id)}
    if status:
        details["status"] = _normalize(status)
    if reason:
        details["reason"] = reason
    raise ApiError(
        "tenant_suspended",
        "This tenant is suspended. Contact your administrator.",
        details=details,
    )


async def set_tenant_status(
    db: AsyncSession,
    tenant_id: object,
    status: str,
    *,
    actor_id: str | None,
    reason: str | None = None,
) -> Tenant:
    """Suspend or restore a tenant, with an audit event.

    Admin-only by contract: the caller in ``admin_console`` is already behind
    ``require_role("admin")``. The audit event is what makes a later
    "we did not suspend it" question answerable.
    """
    from ..services.audit_service import audit_service

    normalized = _normalize(status)
    if normalized not in KNOWN_STATUSES:
        raise ApiError("bad_request", f"Unknown tenant status: {status}")

    tenant_uuid = uuid.UUID(str(tenant_id))
    await _bind_tenant_scope(db, str(tenant_uuid))
    tenant = await db.get(Tenant, tenant_uuid)
    if tenant is None:
        raise ApiError("tenant_not_found", "Tenant not found")

    previous = _normalize(tenant.status)
    tenant.status = normalized
    await db.flush()

    action = "tenant_restored" if normalized == ACTIVE_STATUS else "tenant_suspended"
    metadata: dict[str, object] = {"previous_status": previous, "status": normalized}
    if reason:
        metadata["reason"] = reason
    await audit_service.record_event(
        actor_id=actor_id or "",
        action=action,
        resource="tenant",
        resource_id=str(tenant_uuid),
        tenant_id=str(tenant_uuid),
        metadata=metadata,
        db=db,
    )
    return tenant


def tenant_status_metadata(tenant: Tenant) -> dict[str, object]:
    """Status snapshot used by admin responses."""
    return {
        "tenant_id": str(tenant.id),
        "status": _normalize(tenant.status),
        "updated_at": datetime.now(UTC).isoformat(),
    }
