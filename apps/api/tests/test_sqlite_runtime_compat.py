"""The app's own runtime engine must work on SQLite.

Every conftest registers the PostgreSQL-only SQL functions (``set_config``,
``cosine_distance``, ``app_tenant_for_workspace``) on its *own* test engine.
The app's runtime engine -- the one the tenant middleware, the auth service
and the tenant resolver actually use -- was therefore never exercised by a
test.

The result was a defect the suite could not see: the running app raised
``sqlite3.OperationalError: no such function: set_config`` on every
authenticated request, so signup and login both answered 500 on the app's own
documented dev database (``AGENTS.md``:
``DATABASE__URL="sqlite+aiosqlite:///./dev.db"``).

These tests guard the *wiring*, not just the helper: they assert against the
production engine from ``api.database``, so deleting the
``install_sqlite_function_shims`` call there fails the suite.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from api.database import engine as runtime_engine
from api.sqlite_compat import install_sqlite_function_shims


def _is_sqlite(engine) -> bool:
    return "sqlite" in str(engine.url)


pytestmark = pytest.mark.skipif(
    not _is_sqlite(runtime_engine),
    reason="the production runtime engine is not SQLite in this environment",
)


async def test_runtime_engine_answers_set_config():
    """The production engine answers the GUC call every tenant path makes."""
    async with runtime_engine.connect() as conn:
        value = await conn.scalar(
            text("SELECT set_config('app.tenant_id', :v, true)"),
            {"v": "a-tenant-id"},
        )
    assert value == "a-tenant-id"


async def test_runtime_engine_answers_set_config_for_the_lookup_keys():
    """The pre-auth lookup keys use the same function and the same shim."""
    async with runtime_engine.connect() as conn:
        for key in ("app.lookup_email", "app.lookup_slug", "app.lookup_token_hash"):
            value = await conn.scalar(
                text(f"SELECT set_config('{key}', :v, true)"), {"v": f"v-{key}"}
            )
            assert value == f"v-{key}", key


async def test_runtime_engine_answers_cosine_distance():
    async with runtime_engine.connect() as conn:
        distance = await conn.scalar(
            text("SELECT cosine_distance('[]', '[]')"),
        )
    assert distance == 0.0


async def test_runtime_engine_answers_app_tenant_for_workspace():
    """The resolver must not raise -- it is on the scoped_session path."""
    async with runtime_engine.connect() as conn:
        resolved = await conn.scalar(
            text("SELECT app_tenant_for_workspace(:ws)"),
            {"ws": str(uuid.uuid4())},
        )
    assert resolved is None  # unknown workspace -> no tenant, never an error


async def test_workspace_tenant_resolver_finds_the_owning_tenant(tmp_path):
    """On a real row the resolver answers the same tenant PostgreSQL would."""
    db_path = tmp_path / "resolver.db"
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    install_sqlite_function_shims(eng)

    tenant_id = str(uuid.uuid4())
    user_id = str(uuid.uuid4())
    workspace_id = str(uuid.uuid4())

    async with eng.begin() as conn:
        await conn.execute(
            text("CREATE TABLE users (id TEXT PRIMARY KEY, tenant_id TEXT)")
        )
        await conn.execute(
            text(
                "CREATE TABLE workspaces (id TEXT PRIMARY KEY, user_id TEXT NOT NULL)"
            )
        )
        await conn.execute(
            text("INSERT INTO users (id, tenant_id) VALUES (:u, :t)"),
            {"u": user_id, "t": tenant_id},
        )
        await conn.execute(
            text("INSERT INTO workspaces (id, user_id) VALUES (:w, :u)"),
            {"w": workspace_id, "u": user_id},
        )

    async with eng.connect() as conn:
        resolved = await conn.scalar(
            text("SELECT app_tenant_for_workspace(:ws)"), {"ws": workspace_id}
        )

    await eng.dispose()
    assert resolved == tenant_id
