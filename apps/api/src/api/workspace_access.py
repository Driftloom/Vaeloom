"""One workspace-access decision for the whole API.

Audit finding P0-2 (2026-12-08): seventeen router-local copies of the
"may this caller touch this workspace?" predicate lived in
``api/routers/*.py``. They disagreed on their own contract -- status codes
400/401/403/404/503, owner-or-member vs owner-only vs owner-or-admin vs a
three-tier role list, and three different return shapes (``None``, ``bool``
and the ``Workspace`` row) -- so the same question had seventeen answers and
no two routes could be compared.

This module is the answer. There is one function, :func:`authorize_workspace`,
and one denial family:

======  ==============================================================
401     The caller is not authenticated (no usable caller id).
403     The caller is authenticated but not permitted -- not the owner,
        not a member, holding an insufficient role, or in another
        tenant.
404     The workspace does not exist, or the workspace id is not a
        usable id at all.
503     The store could not be consulted (the dependency is down).
======  ==============================================================

Two rules the family encodes that the copies did not:

* **A denial is never 401 when the caller *is* authenticated.** Several
  copies answered 404 for "you are not a member", which conflates "this
  workspace does not exist" with "you may not see it". Now they are
  distinct: 404 means the resource is gone, 403 means the caller is not
  allowed. The one exception is a workspace in another tenant, which is
  a 403 when the tenant boundary is enforced -- the boundary is a
  permission boundary, not a missing row.
* **A store failure is a 503, never a 500.** The dependency being
  unavailable is not the caller's fault and must not be reported as an
  internal error.

What this module deliberately does **not** change is *who* is allowed.
Each call site states the privilege it requires -- owner-or-member,
owner-only, or a minimum membership role -- and that statement is
preserved exactly from the copy it replaces. See :func:`authorize_workspace`.

Not in scope, and deliberately left alone:

* ``api.middleware.tenant.check_user_workspace_access`` is middleware
  infrastructure, not a router-local copy. It primes the session's RLS
  GUCs before it queries, which is load-bearing for the middleware and
  the queue worker. ``api.routers.orchestrator`` uses it for the same
  reason.
* ``api.dependencies.require_workspace_role`` is a FastAPI dependency
  *factory* over a path parameter. It is now a thin adapter over
  :func:`authorize_workspace`, so the decision it makes is this one.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .roles import has_minimum_role, normalize_role

if TYPE_CHECKING:  # pragma: no cover - import cycle guard, see below
    from .models.schema import Workspace

__all__ = [
    "AUTHORIZATION_CHECK_FAILED",
    "FORBIDDEN_DETAIL",
    "NOT_AUTHENTICATED_DETAIL",
    "WORKSPACE_NOT_FOUND_DETAIL",
    "authorize_workspace",
    "caller_id",
]

WORKSPACE_NOT_FOUND_DETAIL = "Workspace not found"
FORBIDDEN_DETAIL = "Forbidden: User does not have access to specified workspace"
NOT_AUTHENTICATED_DETAIL = "Not authenticated"
AUTHORIZATION_CHECK_FAILED = "Authorization check failed"


def caller_id(current_user: dict | None) -> str | None:
    """The authenticated caller's id, whichever claim carries it.

    The copies each rolled their own claim lookup -- ``sub`` then
    ``user_id`` here, ``sub`` then ``user_id`` then ``id`` there -- and
    several of them raised on a missing id instead of denying. This is
    the one lookup, and it returns ``None`` when there is no usable id
    so the caller can answer 401 rather than crash.
    """
    if not current_user:
        return None
    value = current_user.get("sub") or current_user.get("user_id") or current_user.get("id")
    return str(value) if value else None


def _as_uuid(value: object) -> uuid.UUID | None:
    """Parse an id, returning ``None`` when it is absent or malformed."""
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


async def authorize_workspace(
    db: AsyncSession,
    workspace_id: str | uuid.UUID | None,
    user_id: str | uuid.UUID | None,
    *,
    minimum_role: str | None = None,
    require_ownership: bool = False,
    tenant_id: str | uuid.UUID | None = None,
) -> Workspace:
    """Decide whether the caller may act on the workspace, and return it.

    :param db: the session to read from.
    :param workspace_id: the workspace the caller wants to act on.
    :param user_id: the authenticated caller.
    :param minimum_role: the lowest membership role the caller must hold
        in this workspace. ``None`` means any member will do. The
        workspace owner always passes, whatever this is set to.
    :param require_ownership: when true the caller must be the
        workspace's owner (``workspaces.user_id``) -- *not* merely a
        member whose stored role happens to say ``owner``. This is the
        distinction ``routers/applications.py`` and
        ``routers/capabilities.py`` drew, and it is preserved.
    :param tenant_id: the tenant the caller is authenticated as, when the
        caller knows one. When supplied, the workspace's owning tenant
        must match it.

    Returns the ``Workspace`` row on success.

    Raises :class:`fastapi.HTTPException` with 401 (no usable caller
    id), 404 (no such workspace, or an unusable workspace id), 403 (the
    caller is not permitted) or 503 (the store could not be consulted).
    """
    uid = _as_uuid(user_id)
    if uid is None:
        raise HTTPException(status_code=401, detail=NOT_AUTHENTICATED_DETAIL)

    wid = _as_uuid(workspace_id)
    if wid is None:
        # An id that cannot name a workspace names no workspace. The
        # copies split this between 400 ("Invalid ID format") and 404;
        # the family has no 400, and 404 does not tell a caller whether
        # a malformed id belonged to a real workspace.
        #
        # Fail closed, and never substitute a workspace. One copy in
        # ``routers/capabilities.py`` used to fall back to the caller's
        # first workspace by ``created_at`` when the id was absent: a
        # client that dropped the ``X-Workspace-Id`` header then operated
        # on a workspace it never selected and received a 200 to prove it
        # worked. A cross-tenant write looks identical from the caller's
        # side when they own more than one workspace.
        raise HTTPException(status_code=404, detail=WORKSPACE_NOT_FOUND_DETAIL)

    # Imported lazily: ``models.schema`` imports ``services.encryption``,
    # which imports ``require_role`` from ``api.dependencies``. A
    # module-level import here closes that cycle at collection time.
    from .models.schema import Workspace, WorkspaceUser

    try:
        workspace = (
            await db.execute(select(Workspace).where(Workspace.id == wid))
        ).scalar_one_or_none()
        if workspace is None:
            raise HTTPException(status_code=404, detail=WORKSPACE_NOT_FOUND_DETAIL)

        if workspace.user_id == uid:
            # The owner holds every privilege in the workspace. This is
            # what the role-tiered copy in ``routers/documents.py``
            # stated explicitly ("Owner has all permissions"), and what
            # every other copy did by returning early.
            #
            # The caller and the owner are the same row, so their stored
            # tenants are trivially the same; only the explicit check has
            # anything left to compare.
            await _enforce_tenant_boundary(
                db, uid, workspace.user_id, tenant_id=tenant_id
            )
            return workspace

        await _enforce_tenant_boundary(
            db, uid, workspace.user_id, tenant_id=tenant_id
        )

        if require_ownership:
            raise HTTPException(status_code=403, detail=FORBIDDEN_DETAIL)

        member = (
            await db.execute(
                select(WorkspaceUser).where(
                    WorkspaceUser.workspace_id == wid,
                    WorkspaceUser.user_id == uid,
                )
            )
        ).scalar_one_or_none()
        if member is None:
            raise HTTPException(status_code=403, detail=FORBIDDEN_DETAIL)

        if minimum_role is not None and not has_minimum_role(
            normalize_role(member.role), minimum_role
        ):
            raise HTTPException(
                status_code=403,
                detail=f"Forbidden: Requires workspace role: {minimum_role}",
            )

        return workspace
    except HTTPException:
        raise
    except Exception as exc:
        # The store is unavailable, or the query failed. That is a
        # dependency failure (503), not the caller's fault and not an
        # internal bug in the caller.
        raise HTTPException(
            status_code=503, detail=AUTHORIZATION_CHECK_FAILED
        ) from exc


async def _enforce_tenant_boundary(
    db: AsyncSession,
    caller: uuid.UUID,
    owner: uuid.UUID,
    *,
    tenant_id: str | uuid.UUID | None,
) -> None:
    """Deny a caller whose tenant is not the workspace's tenant.

    A workspace belongs to a tenant through its owner: ``workspaces`` has
    no ``tenant_id`` of its own, so the owner's ``users.tenant_id`` is
    the workspace's tenant.

    The boundary is enforced two ways, and both must hold:

    * **Derived.** The caller's own stored tenant and the owner's
      stored tenant must agree. This is the check the copies were
      missing, and it is the same rule the rest of the codebase
      already applies -- ``api.dependencies.resolve_membership_roles``
      ignores a membership whose workspace is owned by another tenant,
      and ``api.middleware.tenant.check_user_workspace_access``
      filters its join the same way. A cross-tenant membership confers
      nothing here either. When either tenant is unknown (no tenant
      provisioned, or a caller with no stored tenant) there is no
      boundary to enforce and the check is a no-op.
    * **Explicit.** When the caller supplies ``tenant_id`` -- the
      tenant the request was authenticated as -- the owner's tenant
      must equal it. This is the check
      ``api.dependencies.require_workspace_role`` already performed,
      except that it answered 404. The tenant boundary is a
      permission boundary: the caller is authenticated and the
      workspace exists, so the answer is 403.

    A workspace in another tenant is a 403, not a 404. The workspace
    exists; the caller simply may not touch it.
    """
    from .models.schema import User

    owner_tenant: uuid.UUID | None = None
    caller_tenant: uuid.UUID | None = None

    if caller == owner:
        # Same row: the caller's stored tenant *is* the workspace's
        # tenant, so the derived comparison is trivially equal. Only the
        # explicit check has anything to compare, and it needs the
        # owner's stored tenant -- one row, not two.
        if tenant_id is None:
            return
        owner_tenant = (
            await db.execute(select(User.tenant_id).where(User.id == owner))
        ).scalar_one_or_none()
    else:
        rows = (
            await db.execute(
                select(User.id, User.tenant_id).where(User.id.in_([caller, owner]))
            )
        ).all()
        for user_id, tenant in rows:
            if user_id == caller:
                caller_tenant = tenant
            if user_id == owner:
                owner_tenant = tenant

    if (
        caller_tenant is not None
        and owner_tenant is not None
        and str(caller_tenant) != str(owner_tenant)
    ):
        raise HTTPException(status_code=403, detail=FORBIDDEN_DETAIL)

    if tenant_id is not None:
        tid = _as_uuid(tenant_id)
        if tid is None or owner_tenant is None or str(owner_tenant) != str(tid):
            raise HTTPException(status_code=403, detail=FORBIDDEN_DETAIL)
