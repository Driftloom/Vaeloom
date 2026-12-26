from contextvars import ContextVar

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

tenant_context: ContextVar[dict[str, str | None]] = ContextVar("tenant_context", default={})


class TenantContext:
    @staticmethod
    def get() -> dict[str, str | None]:
        return tenant_context.get()

    @staticmethod
    def set(tenant_id: str | None, workspace_id: str | None = None, user_id: str | None = None) -> None:
        tenant_context.set({"tenant_id": tenant_id, "workspace_id": workspace_id, "user_id": user_id})

    @staticmethod
    def clear() -> None:
        tenant_context.set({})

    @staticmethod
    def get_tenant_id() -> str | None:
        return tenant_context.get().get("tenant_id")

    @staticmethod
    def get_workspace_id() -> str | None:
        return tenant_context.get().get("workspace_id")

    @staticmethod
    def get_user_id() -> str | None:
        return tenant_context.get().get("user_id")


async def set_rls_session_vars(
    db: AsyncSession,
    tenant_id: str | None = None,
    workspace_id: str | None = None,
    user_id: str | None = None,
) -> None:
    """Set PostgreSQL session variables for Row Level Security.

    Must be called on each DB session before queries that require RLS isolation.
    Sets app.tenant_id, app.workspace_id, and app.user_id GUCs used by RLS policies.

    Uses SET LOCAL (transaction-scoped) instead of SET (session-scoped).
    Critical for PgBouncer transaction pooling mode — session-scoped SET
    would leak tenant context to the next client on a reused connection.

    Fail-closed: if all context variables are missing, the function returns
    without setting GUCs, causing RLS policies to match zero rows (correct
    behavior for an unset context variable).

    No-op on SQLite (RLS is disabled).
    """
    ctx = TenantContext.get()
    tid = tenant_id or ctx.get("tenant_id")
    wid = workspace_id or ctx.get("workspace_id")
    uid = user_id or ctx.get("user_id")

    if not tid and not wid and not uid:
        return

    try:
        # set_config(..., true) scopes the setting to the current transaction only (equivalent to SET LOCAL).
        # Standard PostgreSQL function call that supports safe parameter binding, safe with PgBouncer.
        if tid:
            await db.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tid)})
        if wid:
            await db.execute(text("SELECT set_config('app.workspace_id', :wid, true)"), {"wid": str(wid)})
        if uid:
            await db.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(uid)})
    except Exception as exc:
        # SQLite or non-PostgreSQL — RLS not applicable, ignore.
        # On PostgreSQL this must never fail silently in production; warn loudly
        # (fail-closed: unset GUCs cause RLS policies to match zero rows).
        import logging as _log
        _log.getLogger(__name__).warning("set_rls_session_vars skipped (fail-closed, zero rows): %s", exc)


async def check_user_workspace_access(session: AsyncSession, workspace_id: str, user_id: str, tenant_id: str | None = None) -> bool:
    """Check if a user has authorized access to a workspace within tenant boundary."""
    import uuid as _uuid

    from sqlalchemy import String, cast, or_, select

    from ..models.schema import User, Workspace, WorkspaceUser

    try:
        ws_uuid = str(_uuid.UUID(str(workspace_id)))
        uid = str(_uuid.UUID(str(user_id)))
    except (ValueError, TypeError):
        return False

    # Establish session RLS variables so RLS policies allow reading workspaces for this user/tenant.
    # Zero-trust: set ALL THREE GUCs (tenant + workspace + user) so workspace-scoped
    # policies never see a NULL workspace and fail open.
    try:
        from sqlalchemy import text as _text
        bind = session.get_bind()
        if getattr(getattr(bind, "dialect", None), "name", "") != "sqlite":
            if tenant_id:
                await session.execute(_text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)})
            await session.execute(_text("SELECT set_config('app.user_id', :uid, true)"), {"uid": uid})
            await session.execute(_text("SELECT set_config('app.workspace_id', :wid, true)"), {"wid": ws_uuid})
    except Exception as exc:
        import logging as _log
        _log.getLogger(__name__).warning("check_user_workspace_access GUC setup failed (fail-closed): %s", exc)
        return False

    stmt = (
        select(Workspace.id)
        .outerjoin(WorkspaceUser, cast(WorkspaceUser.workspace_id, String) == cast(Workspace.id, String))
        .join(User, cast(Workspace.user_id, String) == cast(User.id, String))
        .where(
            cast(Workspace.id, String) == ws_uuid,
            or_(
                cast(Workspace.user_id, String) == uid,
                cast(WorkspaceUser.user_id, String) == uid,
            ),
        )
    )
    if tenant_id:
        try:
            tid_uuid = str(_uuid.UUID(str(tenant_id)))
            stmt = stmt.where(cast(User.tenant_id, String) == tid_uuid)
        except (ValueError, TypeError):
            pass

    res = await session.execute(stmt)
    # This is an EXISTENCE check, not a single-row fetch. The outer join to
    # ``workspace_users`` returns one row per membership, and the owner
    # matches on the ``Workspace.user_id`` branch for EVERY membership row,
    # so a workspace with two members matched the owner twice. Demanding
    # exactly one row raised MultipleResultsFound and answered 500 to the
    # owner of every workspace that had a second member -- which is exactly
    # what accepting an invitation creates.
    return res.first() is not None


class TenantMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, session_factory=None):
        super().__init__(app)
        self.session_factory = session_factory

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Pass OPTIONS preflight through
        if request.method == "OPTIONS":
            return await call_next(request)

        # Skip public paths where workspace context is not applicable
        from .auth import PUBLIC_PATHS, PUBLIC_PREFIX_EXCEPTIONS, PUBLIC_PREFIXES
        path = request.url.path
        if path in PUBLIC_PATHS or (
            path not in PUBLIC_PREFIX_EXCEPTIONS
            and any(path.startswith(p) for p in PUBLIC_PREFIXES)
        ):
            return await call_next(request)

        jwt_tenant_id = getattr(request.state, "tenant_id", None)
        jwt_user_id = getattr(request.state, "user_id", None)
        jwt_workspace_id = getattr(request.state, "workspace_id", None)
        header_workspace_id = (
            request.headers.get("X-Workspace-ID", "")
            or request.headers.get("X-WORKSPACE-ID", "")
            or request.headers.get("x-workspace-id", "")
        )
        workspace_from_path = False
        path_workspace_id = (
            request.path_params.get("workspace_id")
            if hasattr(request, "path_params") and request.path_params
            else None
        )
        if not path_workspace_id:
            import re
            # case-insensitive: an uppercase UUID in the path is still a UUID,
            # and silently ignoring it would fall through to the router's own
            # check rather than failing closed here.
            _m = re.search(r"/workspaces/([a-fA-F0-9-]{36})", path)
            if _m:
                path_workspace_id = _m.group(1)
                workspace_from_path = True
        else:
            workspace_from_path = True
        query_workspace_id = (
            request.query_params.get("workspace_id")
            or request.query_params.get("workspaceId")
            if hasattr(request, "query_params")
            else None
        )

        if jwt_tenant_id:
            tenant_id = str(jwt_tenant_id)
            header_tenant_id = request.headers.get("X-Tenant-ID", "")
            if header_tenant_id and header_tenant_id != tenant_id:
                from ..infrastructure.logging import get_logger
                get_logger(__name__).warning(
                    "Tenant header mismatch: JWT=%s header=%s — using JWT value",
                    tenant_id, header_tenant_id,
                )
        else:
            tenant_id = None

        # A4 — tenant status gate. A suspended tenant must stop serving
        # traffic immediately, including to access tokens minted before the
        # suspension. The middleware is the one place every authenticated
        # request passes through, so the check lives here; login and refresh
        # have their own checks because they are pre-auth paths this
        # middleware skips.
        if tenant_id:
            from ..services.tenant_status import (
                is_tenant_lifecycle_admin_path,
                resolve_tenant_gate_state,
            )

            if not is_tenant_lifecycle_admin_path(path):
                sf_status = self.session_factory
                if sf_status is None:
                    from ..database import async_session_factory as _default_factory

                    sf_status = _default_factory
                async with sf_status() as status_session:
                    gate = await resolve_tenant_gate_state(status_session, tenant_id)
                # The plan and entitlements travel with the status: the tenant
                # rate limiter (A6) needs them, and this is the same row.
                request.state.tenant_status = gate.status
                request.state.tenant_plan = gate.plan
                request.state.tenant_settings = gate.settings
                if (gate.status or "").strip().upper() != "ACTIVE":
                    from .exception_handler import denial as _denial

                    return _denial(
                        403,
                        "This tenant is suspended. Contact your administrator.",
                        request,
                        code="tenant_suspended",
                        details={"tenant_id": tenant_id},
                    )

        # Authoritative Workspace Identity (P0):
        # Client-supplied workspace ID (header, path, or query param) is NEVER authoritative by itself.
        # It must be validated against database ownership or membership for the authenticated user and tenant.
        workspace_id = None
        requested_workspace_id = header_workspace_id or path_workspace_id or query_workspace_id or jwt_workspace_id
        if header_workspace_id:
            workspace_from_path = False

        if requested_workspace_id:
            if not jwt_user_id:
                workspace_id = None
            else:
                import uuid as _uuid

                try:
                    _uuid.UUID(str(requested_workspace_id))
                    _uuid.UUID(str(jwt_user_id))
                except (ValueError, TypeError):
                    from .exception_handler import denial as _denial

                    return _denial(403, "Forbidden: Invalid workspace ID format", request)

                # Lazy import: api.database must not be imported at module top
                # (it would create a database->middleware import cycle at
                # startup). Production mounts TenantMiddleware without an
                # explicit factory, so this path MUST resolve — a missing
                # import here 500s every workspace-scoped request (staging
                # gate finding 2026-09-07: NameError on X-Workspace-ID).
                sf = self.session_factory
                if sf is None:
                    from ..database import async_session_factory as _default_factory

                    sf = _default_factory
                async with sf() as session:
                    has_access = await check_user_workspace_access(session, str(requested_workspace_id), str(jwt_user_id), tenant_id)
                    if not has_access:
                        if path in {"/api/v1/auth/me", "/api/v1/workspaces", "/api/v1/workspaces/"}:
                            workspace_id = None
                        elif workspace_from_path:
                            # The workspace id IS the resource address here, and
                            # the router owning that resource already answers 404
                            # for both "no such workspace" and "not yours". Denying
                            # from the middleware would answer 403 for the second
                            # case, so the status code alone would tell a caller
                            # whether the workspace exists. Fall through with no
                            # workspace claim and let the router decide, which is
                            # exactly what happened before ids were read from the
                            # path - the only thing this adds is correct RLS
                            # scoping when the caller does own it.
                            workspace_id = None
                        else:
                            from .exception_handler import denial as _denial

                            return _denial(403, "Forbidden: Access to specified workspace denied", request)
                    else:
                        workspace_id = str(requested_workspace_id)

        user_id = str(jwt_user_id) if jwt_user_id else None

        request.state.tenant_id = tenant_id
        request.state.workspace_id = workspace_id
        request.state.user_id = user_id
        TenantContext.set(tenant_id, workspace_id, user_id)

        try:
            response = await call_next(request)
            return response
        finally:
            TenantContext.clear()


# Compatibility shims for legacy tests (required for collection)
# Canonical tenant checks use middleware state; these stubs satisfy test imports
# without introducing a second security boundary.
def get_current_tenant(request: Request):  # type: ignore[no-untyped-def]
    tenant_id = getattr(request.state, "tenant_id", None) or TenantContext.get_tenant_id()
    if not tenant_id:
        from fastapi import HTTPException as _HTTPException

        raise _HTTPException(status_code=400, detail="Tenant context is required")
    return {"tenant_id": tenant_id, "workspace_id": TenantContext.get_workspace_id()}


async def require_workspace_access(workspace_id: str, user_id: str | None = None, db=None):  # type: ignore[no-untyped-def]
    """Check that a caller may act on a workspace.

    This used to be a stub whose whole body was "if there is a workspace id,
    return True". Any caller that trusted it got authorization that was
    never performed -- the function's name promised a check and its return
    value claimed one had happened.

    It now delegates to the one canonical decision,
    ``api.workspace_access.authorize_workspace``, so a caller that trusts
    this shim gets the same answer every workspace-scoped route gives.

    The denial family is that function's: 401 (no usable caller), 403 (the
    caller is not permitted), 404 (no such workspace), 503 (the store could
    not be consulted).
    """
    from fastapi import HTTPException as _HTTPException

    if not workspace_id:
        raise _HTTPException(status_code=404, detail="Workspace not found")
    if db is None:
        # There is no session to consult, so the check cannot be performed.
        # A dependency failure is a 503, never a silent pass.
        raise _HTTPException(status_code=503, detail="Authorization check failed")

    from ..workspace_access import authorize_workspace

    await authorize_workspace(db, workspace_id, user_id)
    return True



