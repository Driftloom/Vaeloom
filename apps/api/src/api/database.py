from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from .config import normalize_database_url, settings

connect_args = {}
if "postgresql" in settings.database__url:
    connect_args = {"statement_cache_size": 0, "prepared_statement_cache_size": 0}

engine_kwargs = {
    "pool_pre_ping": True,
    "pool_recycle": 300,
    "echo": (
        settings.database__echo
        if settings.database__echo is not None
        else settings.service_environment == "local"
    ),
    "connect_args": connect_args,
}
if "sqlite" not in settings.database__url:
    engine_kwargs["pool_size"] = getattr(settings, "db_pool_size", 20)
    engine_kwargs["max_overflow"] = getattr(settings, "db_max_overflow", 10)

engine = create_async_engine(
    settings.database__url,
    **engine_kwargs,
)

if "sqlite" in settings.database__url:
    # PostgreSQL-only SQL functions (set_config, cosine_distance,
    # app_tenant_for_workspace) that the tenant/auth paths call on every
    # request. Without them the running app raises "no such function:
    # set_config" and cannot use SQLite -- its own documented dev database --
    # while the test suite passes, because each conftest registers the same
    # shim on its own test engine.
    from .sqlite_compat import install_sqlite_function_shims

    install_sqlite_function_shims(engine)

class RLSGuardedAsyncSession(AsyncSession):
    """AsyncSession subclass that automatically re-applies transaction-scoped RLS GUCs
    (app.tenant_id, app.workspace_id, app.user_id) following any mid-request commit (G-34).
    """

    async def commit(self):
        await super().commit()
        # Re-establish RLS session vars if session continues after commit
        try:
            from .middleware.tenant import TenantContext, set_rls_session_vars

            if (
                TenantContext.get_tenant_id()
                or TenantContext.get_workspace_id()
                or TenantContext.get_user_id()
            ):
                await set_rls_session_vars(self)
        except Exception:
            pass


async_session_factory = async_sessionmaker(engine, class_=RLSGuardedAsyncSession, expire_on_commit=False)


def _migration_url() -> str | None:
    """Owner/migrator URL for DDL + boot migrations (OP-RLS-01).

    Explicit config only (DATABASE_MIGRATION__URL, else VAELOOM_TARGET_URL —
    the same variable the alembic CLI prefers); never derived from the
    runtime URL, so a least-privilege runtime cannot escalate itself.
    """
    import os as _os

    url = (getattr(settings, "database_migration__url", "") or "").strip()
    if not url:
        url = (_os.environ.get("VAELOOM_TARGET_URL", "") or "").strip()
    if not url:
        return None
    return normalize_database_url(url)


def _target_url() -> str | None:
    """The URL boot migrations will actually run against.

    Same resolution Alembic uses, in the same precedence order, so callers can
    decide what to do based on the real target rather than guessing:

    1. ``VAELOOM_TARGET_URL`` - the explicit migrator override
    2. ``DATABASE_MIGRATION__URL`` - the owner/migrator setting
    3. the runtime ``database__url``

    Kept separate from `_migration_url()` on purpose: that one deliberately
    ignores the runtime URL so a least-privilege role cannot escalate itself for
    DDL. Deciding whether to run the chain at all is a different question, and
    needs to know about SQLite, which is the dev and e2e database.
    """
    import os as _os

    for candidate in (
        _os.environ.get("VAELOOM_TARGET_URL", ""),
        getattr(settings, "database_migration__url", ""),
        getattr(settings, "database__url", ""),
    ):
        url = (candidate or "").strip()
        if url:
            return normalize_database_url(url)
    return None


_migration_engine: AsyncEngine | None = None


def get_migration_engine() -> AsyncEngine | None:
    """Engine bound to the owner URL, or None when unconfigured.

    Callers MUST fail closed when they require DDL/privileged access and this
    returns None (never silently fall back to the runtime engine for DDL).
    """
    global _migration_engine
    url = _migration_url()
    if not url:
        return None
    if _migration_engine is None:
        args: dict = {}
        if "postgresql" in url:
            args = {"statement_cache_size": 0, "prepared_statement_cache_size": 0}
        _migration_engine = create_async_engine(
            url, pool_pre_ping=True, pool_size=2, max_overflow=2, connect_args=args
        )
        if "sqlite" in url:
            # Same PostgreSQL-only SQL functions as the runtime engine; the
            # boot path resolves the tenant through them too.
            from .sqlite_compat import install_sqlite_function_shims

            install_sqlite_function_shims(_migration_engine)
    return _migration_engine


async def check_runtime_role() -> dict:
    """OP-RLS-01 startup guard: report the runtime role's BYPASSRLS state.

    Returns {"role": ..., "bypassrls": bool|None}. bypassrls None = not PG
    (SQLite etc. — RLS n/a). Callers decide fail-fast vs warn by environment.
    """
    if "postgresql" not in settings.database__url:
        return {"role": "n/a (non-PG)", "bypassrls": None}
    async with engine.connect() as conn:
        row = await conn.execute(
            text(
                "SELECT current_user AS role, "
                "(SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user) AS bypass"
            )
        )
        r = row.first()
        return {"role": str(r[0]), "bypassrls": None if r[1] is None else bool(r[1])}


def _session_dialect(session) -> str:
    """Detect the live dialect of a session (OP-RLS-01).

    MUST NOT use global settings: sessions may come from test/override
    factories bound to a different backend (e.g. SQLite) than the configured
    runtime URL. PG-only statements (set_config, definer fns) run only on PG.
    """
    for getter in (
        lambda: getattr(getattr(session, "bind", None), "dialect", None),
        lambda: getattr(session.get_bind(), "dialect", None),
    ):
        try:
            dialect = getter()
            name = getattr(dialect, "name", None)
            if name:
                return str(name)
        except Exception:
            continue
    url = getattr(settings, "database__url", "") or ""
    return "postgresql" if "postgresql" in url else "sqlite"


@asynccontextmanager
async def scoped_session(
    workspace_id: str | None = None,
    tenant_id: str | None = None,
    user_id: str | None = None,
    *,
    require: bool = True,
) -> AsyncGenerator[AsyncSession, None]:
    """Worker/background session with explicit RLS context (OP-RLS-01).

    Request paths use get_db() (context comes from TenantMiddleware). Worker
    paths (Temporal activities, queue consumers, daemons, background loop
    tasks) MUST use this helper with payload-derived scope instead of the raw
    factory, otherwise RLS default-deny yields zero rows (or worse, relied on
    the old bypass role).

    Tenant resolution: explicit tenant_id wins; else resolved from
    workspace_id via the SECURITY DEFINER app_tenant_for_workspace() (PG).
    On SQLite this is a plain session (RLS n/a).

    require=True (default): failure to establish GUCs on PostgreSQL raises
    (fail closed). require=False: warn + yield (request-path behavior;
    downstream RLS default-deny still fails closed at the DB).
    """
    import logging as _log

    from .middleware.tenant import TenantContext

    # Resolve the factory through the module globals and fail loudly if it is
    # absent. Referencing the global directly produced
    # `NameError: name 'async_session_factory' is not defined` from inside this
    # generator — which runs lazily, after the caller's own try/except has
    # already returned — so every tool surfaced an opaque NameError instead of
    # the "DB imports unavailable" contract they are written against.
    _factory = globals().get("async_session_factory")
    if _factory is None:
        raise ImportError("DB imports unavailable: async_session_factory")

    async with _factory() as session:
        try:
            if _session_dialect(session) == "postgresql":
                try:
                    tid = tenant_id or TenantContext.get_tenant_id()
                    wid = workspace_id or TenantContext.get_workspace_id()
                    uid = user_id or TenantContext.get_user_id()
                    if wid and not tid:
                        try:
                            tid = await session.scalar(
                                text("SELECT app_tenant_for_workspace(:ws)"),
                                {"ws": str(wid)},
                            )
                            tid = str(tid) if tid else None
                        except Exception:
                            tid = None
                    if tid:
                        await session.execute(
                            text("SELECT set_config('app.tenant_id', :v, true)"),
                            {"v": str(tid)},
                        )
                    if wid:
                        await session.execute(
                            text("SELECT set_config('app.workspace_id', :v, true)"),
                            {"v": str(wid)},
                        )
                    if uid:
                        await session.execute(
                            text("SELECT set_config('app.user_id', :v, true)"),
                            {"v": str(uid)},
                        )
                except Exception as guc_exc:
                    # Mock/closed/foreign sessions (and any transport blip
                    # here) must not break callers that only need a session:
                    # require=True still fails closed below; require=False
                    # yields unscoped (RLS denies appropriately downstream).
                    _log.getLogger(__name__).warning(
                        "scoped_session GUC setup skipped: %s", guc_exc
                    )
                    tid, wid = None, None
                if require and not tid and not wid:
                    raise RuntimeError(
                        "scoped_session: no tenant/workspace scope could be "
                        "established on PostgreSQL (fail closed)"
                    )
            yield session
            await session.commit()
        except Exception:
            with suppress(Exception):
                await session.rollback()
            raise
        # NOTE: no explicit session.close() here. Lifecycle is owned by the
        # context-manager protocol of whatever the factory yields: real
        # AsyncSessions close on __aexit__; test doubles that share one
        # session decide for themselves. An explicit close() would detach ORM
        # state owned by a shared session (regression: refresh-after-lookup).


@asynccontextmanager
async def background_relay_session() -> AsyncGenerator[AsyncSession, None]:
    """A session with the cross-tenant relay opt-in enabled.

    Why this exists
    ---------------
    Migration 0077 scoped ``outbox_events`` to the tenant, because before it
    the table handed the application role an unconditional ``USING (true)``
    grant and any tenant could read any other tenant's pending events.

    The outbox's consumer is not a request. The background relay claims due
    events across *every* tenant -- that is its job, and a policy with no
    branch for it would stall the outbox rather than isolate it. A stalled
    outbox is a lost event, which is a worse failure than a wide read, so the
    relay needs an explicit way in.

    The way in is this function, and only this function. It sets the
    ``app.background_relay`` GUC that the 0077 policy reads:

        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            OR current_setting('app.background_relay', true) = 'on'
        )

    No request path calls this, so a tenant cannot widen its own reach by
    asking for it. The GUC is set transaction-locally (``SET LOCAL``), so it
    cannot leak onto a pooled connection that is later reused for a request --
    which is the same reason ``scoped_session`` uses ``is_local=true``.

    On SQLite the GUC does not exist and RLS does not apply, so this is a
    plain session there.
    """
    _factory = globals().get("async_session_factory")
    if _factory is None:
        raise ImportError("DB imports unavailable: async_session_factory")

    async with _factory() as session:
        try:
            if _session_dialect(session) == "postgresql":
                await session.execute(
                    text("SELECT set_config('app.background_relay', 'on', true)")
                )
            yield session
            await session.commit()
        except Exception:
            with suppress(Exception):
                await session.rollback()
            raise


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_factory() as session:
        try:
            # Set RLS session variables for tenant isolation.
            # Uses SET LOCAL (transaction-scoped) for PgBouncer compatibility.
            # On SQLite, this is a no-op (RLS is disabled).
            try:
                from .middleware.tenant import set_rls_session_vars
                await set_rls_session_vars(session)
            except Exception:
                # SQLite or non-PostgreSQL — RLS not applicable
                pass
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def get_db_read() -> AsyncGenerator[AsyncSession, None]:
    """Dependency for read-only database queries.

    Routes to read replica when configured via DATABASE_REPLICA_URL,
    falling back transparently to the primary engine.
    """
    from .infrastructure.database_router import get_db_read as _get_db_read

    async for session in _get_db_read():
        yield session


async def get_db_write() -> AsyncGenerator[AsyncSession, None]:
    """Dependency for write operations requiring the primary database."""
    async for session in get_db():
        yield session
