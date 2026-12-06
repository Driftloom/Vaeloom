"""SQLite shims for local dev, e2e, and standalone scripts.

Two independent kinds of shim live here:

1. **Type shims** (``install_sqlite_type_shims``) -- the ORM declares
   PostgreSQL-only column types (``JSONB``, ``ARRAY``, ``UUID``,
   ``pgvector.Vector``). SQLite's compiler cannot render them, so SQLite runs
   swap in JSON/String-backed equivalents.

   This must run **before** ``api.models.schema`` is imported: model columns
   capture the dialect type classes at class-definition time, so patching after
   the import changes nothing for already-declared columns.

   ``api.main`` installs this when the database URL points at SQLite.
   Standalone scripts that import models directly
   (``scripts/seed_enterprise.py``) must call it themselves for the same
   reason.

2. **Function shims** (``install_sqlite_function_shims``) -- PostgreSQL-only
   SQL *functions* the app calls at runtime. No import-order constraint: these
   bind to an already-created engine. ``api.database`` installs them on the
   runtime and migration engines.
"""

from __future__ import annotations

import json
import sqlite3
import uuid


def install_sqlite_type_shims() -> None:
    import sqlalchemy.types as sa_types
    from sqlalchemy.dialects.sqlite import JSON as SQLiteJSON

    class MockVector(sa_types.TypeDecorator):
        impl = sa_types.Text
        cache_ok = True

        def __init__(self, dim=None):
            super().__init__()

    import pgvector.sqlalchemy

    pgvector.sqlalchemy.Vector = MockVector

    class MockArray(sa_types.JSON):
        def __init__(self, item_type=None, *args, **kwargs):
            super().__init__(*args, **kwargs)

    class MockUUID(sa_types.TypeDecorator):
        impl = sa_types.String
        cache_ok = True

        def __init__(self, as_uuid=True, *args, **kwargs):
            super().__init__(*args, **kwargs)

        def process_bind_param(self, value, dialect):
            if value is None:
                return None
            return str(value)

        def process_result_value(self, value, dialect):
            if value is None:
                return None
            return value if isinstance(value, uuid.UUID) else uuid.UUID(value) if value else None

    import sqlalchemy.dialects.postgresql as pg

    pg.JSONB = SQLiteJSON
    pg.ARRAY = MockArray
    pg.UUID = MockUUID

    sqlite3.register_adapter(uuid.UUID, lambda u: str(u))
    sqlite3.register_adapter(dict, lambda d: json.dumps(d))
    sqlite3.register_adapter(list, lambda values: json.dumps(values))


def _sqlite_file_path(engine) -> str | None:
    """The on-disk path of a SQLite engine, or None if it has none.

    SQLAlchemy parses ``sqlite:///./x.db`` as the relative path ``./x.db`` and
    ``sqlite:///C:/tmp/x.db`` as ``/C:/tmp/x.db``; the leading slash has to go
    for ``sqlite3.connect`` to recognise the Windows drive letter.
    """
    url = getattr(getattr(engine, "sync_engine", engine), "url", None)
    if url is None:
        return None
    path = url.database
    if not path or path == ":memory:":
        return None
    if len(path) > 2 and path[0] == "/" and path[2] == ":":
        path = path[1:]
    return path


def _make_workspace_tenant_resolver(db_path: str | None):
    """Resolve a workspace's tenant the way migration 0036 does on PostgreSQL.

    The PostgreSQL function is ``SECURITY DEFINER`` and reads
    ``workspaces.user_id -> users.tenant_id``. SQLite has no SECURITY DEFINER,
    and a user-defined function cannot run a query against the connection that
    is calling it, so this opens a short-lived read connection to the same
    file.

    It returns None on any failure -- including SQLite's "database is locked",
    which is the honest answer when the caller holds a write transaction.
    Callers treat None as "tenant unknown" and fall back to the tenant id they
    were given, so this never widens access: it only ever fills in a tenant
    that the caller could not supply.
    """

    def _resolve(workspace_id):
        if not db_path or not workspace_id:
            return None
        try:
            conn = sqlite3.connect(db_path, timeout=0.25)
            try:
                row = conn.execute(
                    "SELECT u.tenant_id FROM workspaces w "
                    "JOIN users u ON u.id = w.user_id WHERE w.id = ?",
                    (str(workspace_id),),
                ).fetchone()
            finally:
                conn.close()
            return str(row[0]) if row and row[0] else None
        except Exception:
            return None

    return _resolve


def install_sqlite_function_shims(engine) -> None:
    """Register the PostgreSQL-only SQL functions the app calls on SQLite.

    ``set_config(name, value, is_local)`` is how the app scopes RLS session
    GUCs on PostgreSQL: the tenant, workspace and user ids on every
    authenticated request, plus the lookup keys used before a user is
    authenticated (``app.lookup_email``, ``app.lookup_slug``,
    ``app.lookup_token_hash``). SQLite has neither session GUCs nor RLS, so
    the function is a no-op that returns the value it was asked to set.

    Without it the running app raises
    ``sqlite3.OperationalError: no such function: set_config`` on every
    tenant/auth path, and the app cannot run on its own documented dev
    database. The test suite never caught it: every conftest registers the
    same shim on its own test engine, so the app's runtime engine -- the one
    the middleware, the auth service and the tenant resolver actually use --
    was never exercised by a test.
    """
    from sqlalchemy import event

    sync_engine = getattr(engine, "sync_engine", engine)
    resolve_workspace_tenant = _make_workspace_tenant_resolver(
        _sqlite_file_path(sync_engine)
    )

    @event.listens_for(sync_engine, "connect")
    def _register_postgres_only_functions(dbapi_connection, _connection_record):
        # set_config(name, value, is_local) -> value. No-op on SQLite.
        dbapi_connection.create_function(
            "set_config", 3, lambda _name, value, _is_local: value
        )
        # pgvector's cosine distance. The vector column is plain text on
        # SQLite, so every distance is 0.0 -- the same stand-in the test
        # conftest uses.
        dbapi_connection.create_function("cosine_distance", 2, lambda _a, _b: 0.0)
        # Migration 0036's SECURITY DEFINER workspace -> tenant resolver.
        dbapi_connection.create_function(
            "app_tenant_for_workspace", 1, resolve_workspace_tenant
        )
