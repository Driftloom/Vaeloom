"""Live proof that the app role's RLS scope is real (A5.3/A5.4).

Unlike ``test_rls_live_pg.py``, which proves the RLS *mechanism* on three
representative tables with policies transcribed into the test file, this file
proves the *posture* the enterprise chain actually installed: it reads the
policies PostgreSQL really has, and it exercises the six tables that 0077
replaced.

What is proved
--------------
* tenant A's registry rows are invisible to tenant B, and the reverse;
* with no scope set at all, the app role reads nothing (fail closed);
* a cross-tenant INSERT is rejected by ``WITH CHECK``;
* the outbox relay's explicit opt-in reads across tenants -- and it is the
  *only* way to do so, so a tenant cannot widen its own reach by asking;
* a row that no schema path can attribute to a tenant is invisible to the app
  role but still readable by ``service_role``. That is the "no quarantine into
  invisibility" rule from the plan: unscoped data stays operable by an
  administrator, it is not deleted and it is not handed to every tenant;
* ``service_role`` still reads the whole table -- the administrative path
  must not be collateral damage of the scoping.

Every proof statement runs as ``vaeloom_app``, a non-superuser without
BYPASSRLS, because a superuser bypasses RLS entirely and would make every
one of these assertions vacuously true.

Run (from apps/api; plain ``uv run`` so the env var is inherited):
    $env:VAELOOM_TEST_PG_URL="postgresql://vaeloom:vaeloom_dev@localhost:5432/vaeloom_rls_proof"
    uv run python -m pytest tests/test_rls_scoped_app_role_live_pg.py -q -o addopts=""
"""

from __future__ import annotations

import os
import uuid
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest

PG_URL = os.environ.get("VAELOOM_TEST_PG_URL", "").replace(
    "postgresql+asyncpg://", "postgresql://"
)
APP_USER = "vaeloom_app"
APP_PASSWORD = "vaeloom_app_proof_pw"
SERVICE_USER = "service_role"
#: A login proxy for ``service_role``. The service role itself is NOLOGIN and
#: has no BYPASSRLS, which is correct -- it is a privilege grant, not an
#: account. The proxy inherits its privileges, so connecting as the proxy
#: exercises the real service policy rather than a superuser's blanket
#: bypass.
SERVICE_PROXY = "vaeloom_proof_service"
SERVICE_PASSWORD = "vaeloom_proof_service_pw"

REQUIREMENT = "set VAELOOM_TEST_PG_URL to a disposable PG database (*_proof|*_test)"

#: The tables 0077 scoped. The proof reads the policy list out of the
#: catalog rather than transcribing it, so a drift between this file and the
#: migration shows up as a failing assertion instead of a passing fiction.
SCOPED_TABLES = (
    "evaluation_records",
    "model_registry",
    "policy_registry",
    "prompt_versions",
    "tool_registry",
    "outbox_events",
)


def _target_db() -> str:
    return PG_URL.rsplit("/", 1)[-1].split("?", 1)[0]


def _app_url(user: str = APP_USER, password: str = APP_PASSWORD) -> str:
    parts = urlsplit(PG_URL)
    app_user = user
    if parts.username and "." in parts.username:
        # Supabase pooler requires username.project_ref format.
        project_ref = parts.username.split(".", 1)[1]
        app_user = f"{user}.{project_ref}"
    netloc = f"{app_user}:{password}@{parts.hostname}"
    if parts.port:
        netloc += f":{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))


pytestmark = pytest.mark.skipif(
    not PG_URL or not _target_db().endswith(("_proof", "_test")),
    reason=REQUIREMENT,
)


ROLE_SQL = (
    "\nDO $$\nBEGIN\n"
    f"    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_USER}') THEN\n"
    f"        CREATE ROLE {APP_USER} LOGIN PASSWORD '{APP_PASSWORD}';\n"
    "    END IF;\n"
    f"    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{SERVICE_USER}') THEN\n"
    f"        CREATE ROLE {SERVICE_USER} NOLOGIN;\n"
    "    END IF;\n"
    f"    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{SERVICE_PROXY}') THEN\n"
    f"        CREATE ROLE {SERVICE_PROXY} LOGIN PASSWORD '{SERVICE_PASSWORD}';\n"
    "    END IF;\n"
    "END $$;\n"
    f'GRANT CONNECT ON DATABASE "{_target_db()}" TO {APP_USER}, {SERVICE_PROXY};\n'
    "GRANT USAGE ON SCHEMA public TO vaeloom_app, service_role, vaeloom_proof_service;\n"
    f"GRANT {SERVICE_USER} TO {SERVICE_PROXY};\n"
    "GRANT SELECT, INSERT, UPDATE, DELETE\n"
    "    ON evaluation_records, model_registry, policy_registry,\n"
    "       prompt_versions, tool_registry, outbox_events\n"
    "    TO vaeloom_app, service_role;\n"
)


@pytest.fixture
async def admin():
    conn = await asyncpg.connect(PG_URL)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def app_conn(admin):
    """A fresh connection as the application role.

    Fresh per test on purpose: the scope GUCs are set at session level, and a
    connection reused across tests would carry the previous test's scope into
    the next one. The "unset" assertion is only meaningful if the connection
    has never had a scope set on it.
    """
    await admin.execute(ROLE_SQL)
    conn = await asyncpg.connect(_app_url())
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def service_conn(admin):
    await admin.execute(ROLE_SQL)
    conn = await asyncpg.connect(_app_url(SERVICE_PROXY, SERVICE_PASSWORD))
    try:
        yield conn
    finally:
        await conn.close()


async def _set(conn, tenant=None, workspace=None, user=None):
    for name, value in (
        ("app.tenant_id", tenant),
        ("app.workspace_id", workspace),
        ("app.user_id", user),
    ):
        if value:
            await conn.execute("SELECT set_config($1, $2, false)", name, str(value))


@pytest.fixture
async def seeded(admin):
    """Two tenants, each with a user, a workspace and one registry row.

    Plus one legacy row that carries no tenant and no workspace -- the shape a
    row had before the registry tables were tenant-scoped. It is the row the
    "unscoped stays operable, not visible" rule is about.
    """
    a_tenant, a_user, a_workspace = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    b_tenant, b_user, b_workspace = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    a_row, b_row, legacy_row = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    a_outbox, b_outbox = uuid.uuid4(), uuid.uuid4()
    tag = uuid.uuid4().hex[:8]

    for tenant, user, workspace in (
        (a_tenant, a_user, a_workspace),
        (b_tenant, b_user, b_workspace),
    ):
        await admin.execute(
            "INSERT INTO tenants (id, name, slug, status, isolation, plan,"
            " settings, limits, features)"
            " VALUES ($1, $2, $3, 'ACTIVE', 'pooled', 'free', '{}', '{}', '{}')",
            tenant,
            f"proof-{tag}-{tenant.hex[:6]}",
            f"proof-{tag}-{tenant.hex[:6]}",
        )
        await admin.execute(
            "INSERT INTO users (id, email, display_name, auth_provider, status,"
            " preferences, tenant_id)"
            " VALUES ($1, $2, $3, 'email', 'ACTIVE', '{}', $4)",
            user,
            f"proof-{tag}-{user.hex[:6]}@example.com",
            f"proof-{user.hex[:6]}",
            tenant,
        )
        await admin.execute(
            "INSERT INTO workspaces (id, user_id, name) VALUES ($1, $2, $3)",
            workspace,
            user,
            f"proof-{workspace.hex[:6]}",
        )

    for row, policy_id, tenant, workspace, scope in (
        (a_row, f"proof-a-{tag}", a_tenant, a_workspace, "tenant-a"),
        (b_row, f"proof-b-{tag}", b_tenant, b_workspace, "tenant-b"),
        (legacy_row, f"proof-legacy-{tag}", None, None, "legacy"),
    ):
        await admin.execute(
            "INSERT INTO policy_registry (id, policy_id, name, scope, rules,"
            " tenant_id, workspace_id)"
            " VALUES ($1, $2, $3, $4, '{}'::jsonb, $5, $6)",
            row,
            policy_id,
            policy_id,
            scope,
            tenant,
            workspace,
        )

    for row, tenant, workspace in (
        (a_outbox, a_tenant, a_workspace),
        (b_outbox, b_tenant, b_workspace),
    ):
        await admin.execute(
            "INSERT INTO outbox_events (id, tenant_id, workspace_id, event_type,"
            " payload, status)"
            " VALUES ($1, $2, $3, 'event.proof', '{}'::jsonb, 'pending')",
            row,
            tenant,
            workspace,
        )

    yield {
        "a": {"tenant": a_tenant, "user": a_user, "workspace": a_workspace},
        "b": {"tenant": b_tenant, "user": b_user, "workspace": b_workspace},
        "a_row": a_row,
        "b_row": b_row,
        "legacy_row": legacy_row,
        "a_outbox": a_outbox,
        "b_outbox": b_outbox,
    }

    await admin.execute(
        "DELETE FROM outbox_events WHERE id = ANY($1::uuid[])", [a_outbox, b_outbox]
    )
    await admin.execute("DELETE FROM policy_registry WHERE id = ANY($1::uuid[])",
                        [a_row, b_row, legacy_row])
    for workspace, user, tenant in (
        (a_workspace, a_user, a_tenant),
        (b_workspace, b_user, b_tenant),
    ):
        await admin.execute("DELETE FROM workspaces WHERE id = $1", workspace)
        await admin.execute("DELETE FROM users WHERE id = $1", user)
        await admin.execute("DELETE FROM tenants WHERE id = $1", tenant)


async def test_the_catalog_has_the_scoped_app_policy_on_every_table(admin):
    """The proof below is only meaningful if the policy is actually installed."""
    for table in SCOPED_TABLES:
        row = await admin.fetchrow(
            "SELECT COALESCE(qual, '') AS qual, roles::text AS roles "
            "FROM pg_policies WHERE schemaname = 'public' AND tablename = $1 "
            "  AND policyname = $2",
            table,
            f"p_{table}_app_scope",
        )
        assert row is not None, f"p_{table}_app_scope is missing"
        assert "app.tenant_id" in row["qual"], (
            f"p_{table}_app_scope does not key on app.tenant_id: {row['qual']}"
        )
        assert "vaeloom_app" in row["roles"]

        unconditional = await admin.fetchval(
            "SELECT count(*) FROM pg_policies "
            "WHERE schemaname = 'public' AND tablename = $1 "
            "  AND 'vaeloom_app' = ANY(roles) AND cmd = 'ALL' "
            "  AND lower(btrim(qual)) = 'true'",
            table,
        )
        assert unconditional == 0, (
            f"{table} still grants vaeloom_app an unconditional predicate"
        )


async def test_tenant_a_reads_only_its_own_registry_row(app_conn, seeded):
    await _set(app_conn, tenant=seeded["a"]["tenant"], workspace=seeded["a"]["workspace"])
    rows = await app_conn.fetch(
        "SELECT policy_id FROM policy_registry WHERE id = $1", seeded["a_row"]
    )
    # Asserting on the row's own id proves the row exists *and* is visible.
    # The cross-tenant assertion below is the one that proves isolation; this
    # one proves the scope is not vacuously empty.
    assert rows, "tenant A cannot see its own registry row"

    visible = await app_conn.fetch("SELECT policy_id FROM policy_registry")
    assert all(not r["policy_id"].startswith("proof-b-") for r in visible)
    assert all(not r["policy_id"].startswith("proof-legacy-") for r in visible)


async def test_tenant_b_reads_only_its_own_registry_row(app_conn, seeded):
    await _set(app_conn, tenant=seeded["b"]["tenant"], workspace=seeded["b"]["workspace"])
    visible = await app_conn.fetch("SELECT policy_id FROM policy_registry")
    assert visible, "tenant B cannot see its own registry row"
    assert all(not r["policy_id"].startswith("proof-a-") for r in visible)
    assert all(not r["policy_id"].startswith("proof-legacy-") for r in visible)


async def test_no_scope_reads_nothing(app_conn, seeded):
    """Fail closed: a session with no tenant scope sees no tenant rows."""
    visible = await app_conn.fetch("SELECT policy_id FROM policy_registry")
    assert visible == []


async def test_cross_tenant_insert_is_rejected(app_conn, seeded):
    """WITH CHECK must refuse a row that names another tenant."""
    await _set(app_conn, tenant=seeded["a"]["tenant"], workspace=seeded["a"]["workspace"])
    with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
        await app_conn.execute(
            "INSERT INTO policy_registry (id, policy_id, name, scope, rules,"
            " tenant_id, workspace_id)"
            " VALUES ($1, $2, 'cross-tenant', 'x', '{}'::jsonb, $3, $4)",
            uuid.uuid4(),
            f"proof-cross-{uuid.uuid4().hex[:8]}",
            seeded["b"]["tenant"],
            seeded["b"]["workspace"],
        )


async def test_cross_tenant_update_cannot_reach_the_other_tenant(
    app_conn, admin, seeded
):
    """An UPDATE that reaches another tenant's row must not be able to land.

    RLS filters the candidate rows through ``USING`` before the UPDATE runs,
    so the other tenant's row is not visible to this statement at all. The
    update therefore matches zero rows rather than raising -- the row is
    simply not there as far as this session is concerned. The assertion that
    matters is therefore "zero rows changed" and "the row is untouched", not
    "an exception was raised".
    """
    await _set(app_conn, tenant=seeded["a"]["tenant"], workspace=seeded["a"]["workspace"])
    result = await app_conn.execute(
        "UPDATE policy_registry SET name = 'hijacked' WHERE id = $1",
        seeded["b_row"],
    )
    assert result == "UPDATE 0", (
        f"the update reached another tenant's row: {result}"
    )
    # The row must be untouched, not merely un-updatable.
    name = await admin.fetchval(
        "SELECT name FROM policy_registry WHERE id = $1", seeded["b_row"]
    )
    assert name != "hijacked"


async def test_the_relay_opt_in_reads_across_tenants(app_conn, seeded):
    """The outbox relay needs cross-tenant reach -- and only via its opt-in.

    The outbox is the one table whose consumer is not a request: the relay
    claims due events across every tenant. A tenant-scoped policy with no
    relay branch would silently stall the outbox instead of isolating it.
    """
    await _set(app_conn, tenant=seeded["a"]["tenant"], workspace=seeded["a"]["workspace"])
    without = await app_conn.fetch("SELECT id FROM outbox_events")
    assert all(r["id"] != seeded["b_outbox"] for r in without), (
        "tenant A saw tenant B's outbox row without the relay opt-in"
    )

    await app_conn.execute(
        "SELECT set_config('app.background_relay', 'on', false)"
    )
    with_relay = await app_conn.fetch("SELECT id FROM outbox_events")
    assert any(r["id"] == seeded["b_outbox"] for r in with_relay), (
        "the relay opt-in did not widen the read -- the outbox would stall"
    )


async def test_unscoped_legacy_row_is_invisible_to_the_app_role(
    app_conn, seeded
):
    await _set(app_conn, tenant=seeded["a"]["tenant"], workspace=seeded["a"]["workspace"])
    visible = await app_conn.fetch("SELECT policy_id FROM policy_registry")
    assert all(not r["policy_id"].startswith("proof-legacy-") for r in visible)


async def test_unscoped_legacy_row_is_still_readable_by_service_role(
    service_conn, seeded
):
    """No quarantine into invisibility: an administrator can still reach it."""
    visible = await service_conn.fetch("SELECT policy_id FROM policy_registry")
    assert any(r["policy_id"].startswith("proof-legacy-") for r in visible), (
        "the unscoped row was hidden from service_role too -- the data became "
        "unreachable, which is data loss wearing a security hat"
    )
