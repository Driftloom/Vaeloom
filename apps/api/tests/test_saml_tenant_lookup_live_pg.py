"""Live proof that the SAML tenant lookup is scoped before it reads (A3).

``resolve_tenant`` binds an IdP to a tenant either by id or by slug. The slug
branch set ``app.lookup_slug`` before reading; the id branch did not set any
scope at all, so it read the tenant row by primary key with the session
unscoped. On SQLite that is invisible -- SQLite has no RLS, so the row is
simply there. On PostgreSQL the read returns zero rows, because
``p_tenants_select`` admits a tenant only when the session names it, and the
callback then reports ``503 sso_not_provisioned`` for an IdP that is configured
perfectly well.

That is a failure mode SQLite cannot catch, so it is proved here against a
real PostgreSQL, as the application role.

What is proved
--------------
* the negative control -- an unscoped app-role session cannot read the tenant
  row at all, so a passing resolution cannot be a blanket bypass;
* binding by tenant **id** resolves the tenant;
* binding by tenant **slug** still resolves the tenant.

Every statement runs as ``vaeloom_app``, a non-superuser without BYPASSRLS.
A superuser bypasses RLS entirely and would make all of this vacuously true.

Run (from apps/api; plain ``uv run`` so the env var is inherited):
    $env:VAELOOM_TEST_PG_URL="postgresql://vaeloom:vaeloom_dev@localhost:5432/vaeloom_rls_proof"
    uv run python -m pytest tests/test_saml_tenant_lookup_live_pg.py -q -o addopts=""
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

PG_URL = os.environ.get("VAELOOM_TEST_PG_URL", "").replace(
    "postgresql+asyncpg://", "postgresql://"
)
APP_USER = "vaeloom_app"
APP_PASSWORD = "vaeloom_app_proof_pw"

REQUIREMENT = "set VAELOOM_TEST_PG_URL to a disposable PG database (*_proof|*_test)"

pytestmark = pytest.mark.skipif(
    not PG_URL or not PG_URL.rsplit("/", 1)[-1].split("?", 1)[0].endswith(
        ("_proof", "_test")
    ),
    reason=REQUIREMENT,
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


ROLE_SQL = (
    "\nDO $$\nBEGIN\n"
    f"    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_USER}') THEN\n"
    f"        CREATE ROLE {APP_USER} LOGIN PASSWORD '{APP_PASSWORD}';\n"
    "    END IF;\n"
    "END $$;\n"
    f'GRANT CONNECT ON DATABASE "{_target_db()}" TO {APP_USER};\n'
    "GRANT USAGE ON SCHEMA public TO vaeloom_app;\n"
    "GRANT SELECT, INSERT, UPDATE, DELETE ON tenants TO vaeloom_app;\n"
)


@pytest.fixture
async def admin():
    conn = await asyncpg.connect(PG_URL)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def seeded_tenant(admin):
    """One tenant with a verified domain, plus one with a different domain.

    The second tenant exists so the proof can show the lookup is a *scoped*
    lookup and not a read of whichever tenant happens to be first.
    """
    tag = uuid.uuid4().hex[:8]
    tenant_id = uuid.uuid4()
    other_id = uuid.uuid4()
    domain = f"proof-{tag}.test"

    for tenant, name, tenant_domain in (
        (tenant_id, f"proof-saml-{tag}", domain),
        (other_id, f"proof-saml-other-{tag}", f"other-{tag}.test"),
    ):
        await admin.execute(
            "INSERT INTO tenants (id, name, slug, domain, status, isolation, plan,"
            " domain_verified_at, settings, limits, features)"
            " VALUES ($1, $2, $2, $3, 'ACTIVE', 'pooled', 'free', $4,"
            " '{}', '{}', '{}')",
            tenant,
            name,
            tenant_domain,
            datetime.now(UTC),
        )

    yield {
        "tenant_id": tenant_id,
        "other_tenant_id": other_id,
        "domain": domain,
    }

    await admin.execute(
        "DELETE FROM tenants WHERE id = ANY($1::uuid[])", [tenant_id, other_id]
    )


@pytest.fixture
async def app_session_factory(admin):
    """A session factory bound to the *application* role."""
    await admin.execute(ROLE_SQL)
    engine = create_async_engine(
        _app_url().replace("postgresql://", "postgresql+asyncpg://"),
        poolclass=None,
    )
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def test_an_unscoped_app_session_cannot_read_the_tenant_row(admin, seeded_tenant):
    """The negative control.

    If this ever returned a row, the positive assertions below would be
    meaningless -- they would be proving that the app role can read every
    tenant, not that the lookup scopes itself.
    """
    await admin.execute(ROLE_SQL)
    conn = await asyncpg.connect(_app_url())
    try:
        rows = await conn.fetch(
            "SELECT id FROM tenants WHERE id = $1", seeded_tenant["tenant_id"]
        )
        assert rows == [], (
            "the app role read a tenant row with no scope set; the RLS proof "
            "below would be vacuous"
        )
    finally:
        await conn.close()


async def test_binding_by_tenant_id_resolves_the_tenant(
    app_session_factory, seeded_tenant
):
    """The branch that was broken."""
    from api.services.saml_identity import resolve_tenant

    factory = app_session_factory
    async with factory() as session:
        tenant = await resolve_tenant(
            session,
            {"tenant_id": str(seeded_tenant["tenant_id"])},
            f"someone@{seeded_tenant['domain']}",
        )
        assert str(tenant.id) == str(seeded_tenant["tenant_id"])


async def test_binding_by_tenant_slug_still_resolves_the_tenant(
    app_session_factory, seeded_tenant, admin
):
    """The branch that already worked; it must keep working."""
    from api.services.saml_identity import resolve_tenant

    slug = await admin.fetchval(
        "SELECT slug FROM tenants WHERE id = $1", seeded_tenant["tenant_id"]
    )

    factory = app_session_factory
    async with factory() as session:
        tenant = await resolve_tenant(
            session,
            {"tenant_slug": slug},
            f"someone@{seeded_tenant['domain']}",
        )
        assert str(tenant.id) == str(seeded_tenant["tenant_id"])
