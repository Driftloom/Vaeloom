from collections.abc import AsyncGenerator
import uuid

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import settings
from .database import get_db as _get_db
from .roles import ROLE_ORDER, has_minimum_role, normalize_role

# Backwards-compatible name: routers and tests import ``ROLE_HIERARCHY`` from
# here. It is the same table as ``api.roles.ROLE_ORDER``.
ROLE_HIERARCHY: dict[str, int] = ROLE_ORDER


async def get_settings() -> dict:
    return settings.model_dump()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async for session in _get_db():
        yield session


async def get_current_user(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


async def get_current_user_optional(request: Request) -> dict | None:
    return getattr(request.state, "user", None)


async def get_tenant_id(request: Request) -> str | None:
    return getattr(request.state, "tenant_id", None)


async def get_user_id(request: Request) -> str | None:
    return getattr(request.state, "user_id", None)


async def get_workspace_id(request: Request) -> str | None:
    """Authoritative workspace identity derived from the authenticated request context.

    This is the security boundary for workspace scoping: it is sourced from the
    TenantMiddleware-populated request state (set during authentication), NOT from
    client-supplied query/body parameters. Service-layer queries MUST enforce this
    value to prevent cross-workspace data leakage within the same tenant.
    """
    return getattr(request.state, "workspace_id", None)


def _as_uuid(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


async def resolve_membership_roles(
    db: AsyncSession,
    user_id: str | None,
    tenant_id: str | None = None,
) -> list[str]:
    """Resolve a user's effective roles from persisted membership.

    Sources, in order of authority:

    * workspace ownership (``workspaces.user_id``) — signup creates a workspace
      without a ``workspace_users`` row, so ownership must count;
    * ``workspace_users.role`` for every workspace the user belongs to.

    When ``tenant_id`` is supplied, both sources are restricted to workspaces
    whose owner belongs to that tenant. That is what stops the existing
    cross-tenant invitation path from conferring a role: a membership row in
    another tenant's workspace is ignored. A caller whose stored tenant does
    not match the authenticated tenant resolves to no roles (fail closed).

    The token is never consulted. ``roles``/``realm_access.roles`` claims are
    ignored by design (D-061).
    """
    uid = _as_uuid(user_id)
    if uid is None:
        return []

    # Imported lazily: ``models.schema`` imports ``services.encryption``, which
    # imports ``require_role`` from this module. A module-level import here
    # closes that cycle at collection time.
    from .models.schema import User, Workspace, WorkspaceUser

    if tenant_id:
        tid = _as_uuid(tenant_id)
        if tid is None:
            return []
        stored_tenant = (
            await db.execute(select(User.tenant_id).where(User.id == uid))
        ).scalar_one_or_none()
        if stored_tenant is None or str(stored_tenant) != str(tid):
            return []

    roles: set[str] = set()

    owns_workspace = (
        await db.execute(select(Workspace.id).where(Workspace.user_id == uid).limit(1))
    ).scalar_one_or_none()
    if owns_workspace is not None:
        roles.add("owner")

    membership_stmt = (
        select(WorkspaceUser.role)
        .join(Workspace, Workspace.id == WorkspaceUser.workspace_id)
        .join(User, User.id == Workspace.user_id)
        .where(WorkspaceUser.user_id == uid)
    )
    if tenant_id:
        membership_stmt = membership_stmt.where(User.tenant_id == _as_uuid(tenant_id))

    for raw_role in (await db.execute(membership_stmt)).scalars():
        normalized = normalize_role(raw_role)
        if normalized:
            roles.add(normalized)

    return sorted(roles)


async def get_membership_roles(
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(_get_db),
) -> list[str]:
    """Per-request role resolution (D-061). Never reads token role claims."""
    user_id = getattr(request.state, "user_id", None) or current_user.get("sub")
    tenant_id = getattr(request.state, "tenant_id", None) or current_user.get("tenant_id")
    return await resolve_membership_roles(db, user_id=user_id, tenant_id=tenant_id)


def require_role(role: str):
    async def role_checker(
        current_user: dict = Depends(get_current_user),
        user_roles: list[str] = Depends(get_membership_roles),
    ):
        if not current_user:
            raise HTTPException(status_code=401, detail="Not authenticated")
        if not any(has_minimum_role(actual, role) for actual in user_roles):
            raise HTTPException(status_code=403, detail=f"Requires role: {role}")
        return current_user

    return role_checker


def require_workspace_role(role: str = "admin", workspace_param: str = "workspace_id"):
    """Authorize one workspace, not "some workspace in the tenant".

    ``require_role`` answers "does this user hold the role anywhere?". That is
    the wrong question for an endpoint keyed by ``workspace_id``: an admin of
    workspace A would pass for workspace B. This dependency resolves the path
    workspace, requires the caller's tenant to own it, and then requires the
    caller to be the owner or to hold at least ``role`` in **that** workspace.

    Returns the workspace id as a string. The route re-loads the workspace in
    its own session; no ORM object crosses the dependency boundary.
    """

    async def checker(
        request: Request,
        current_user: dict = Depends(get_current_user),
        db: AsyncSession = Depends(_get_db),
    ) -> str:
        raw_workspace_id = request.path_params.get(workspace_param)
        try:
            workspace_id = uuid.UUID(str(raw_workspace_id))
        except (TypeError, ValueError):
            raise HTTPException(status_code=404, detail="Workspace not found")

        from .models.schema import User, Workspace, WorkspaceUser

        workspace = await db.get(Workspace, workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail="Workspace not found")

        tenant_id = getattr(request.state, "tenant_id", None) or current_user.get("tenant_id")
        owner_tenant = (
            await db.execute(select(User.tenant_id).where(User.id == workspace.user_id))
        ).scalar_one_or_none()
        if tenant_id is None or str(owner_tenant) != str(tenant_id):
            # 404, not 403: a 403 confirms that a foreign workspace id exists.
            raise HTTPException(status_code=404, detail="Workspace not found")

        caller_id = current_user.get("sub") or current_user.get("id")
        if str(workspace.user_id) == str(caller_id):
            return str(workspace.id)

        stored_role = (
            await db.execute(
                select(WorkspaceUser.role).where(
                    WorkspaceUser.workspace_id == workspace.id,
                    WorkspaceUser.user_id == uuid.UUID(str(caller_id)),
                )
            )
        ).scalar_one_or_none()
        if not stored_role or not has_minimum_role(normalize_role(stored_role), role):
            raise HTTPException(status_code=403, detail=f"Requires workspace role: {role}")
        return str(workspace.id)

    return checker

