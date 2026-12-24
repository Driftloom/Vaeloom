"""SAML one-time request cache and verified tenant domains (0074).

Revision ID: 0074
Revises: 0073
Create Date: 2026-12-05

Why this exists
---------------
``/auth/saml/login`` minted an AuthnRequest id and then forgot it, and
``/auth/saml/callback`` never looked at ``InResponseTo``: a captured assertion
could be replayed for as long as it stayed inside ``NotOnOrAfter``. The
callback also created a tenantless ``User`` when the address was unknown.

This revision adds:

* ``saml_request_cache`` — request id, optional tenant, server-held
  ``RelayState``, expiry and a one-time consumption timestamp. The callback
  consumes the row with a conditional ``UPDATE``; a second presentation of the
  same response finds zero rows and is rejected.
* ``tenants.domain_verified_at`` — JIT SSO will only place a new identity in a
  tenant whose email domain has been proven. Existing tenants stay NULL, which
  is the honest state: no domain has been verified for them.

RLS
---
``saml_request_cache`` is forced-RLS. Its only legitimate scope before
authentication is the request id itself, so the policy admits a row exactly
when ``request_id`` matches ``app.lookup_saml_request_id``. An unset GUC yields
NULL and therefore no rows (fail closed). No tenant-wide read is granted: the
callback never needs to enumerate other requests.

Downgrade drops the table and the column. Both are additions; no pre-existing
data is touched.
"""

from __future__ import annotations

import importlib.util
import pathlib
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

TABLE = "saml_request_cache"
POLICY = "p_saml_request_cache_scoped"

_SCOPED_PREDICATE = """
                request_id = NULLIF(current_setting('app.lookup_saml_request_id', true), '')
"""


def _load_strict_exec():
    path = pathlib.Path(__file__).resolve().parent.parent / "_strict_exec.py"
    spec = importlib.util.spec_from_file_location("alembic_strict_exec", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.strict_exec


strict_exec = _load_strict_exec()

revision: str = "0074"
down_revision: Union[str, None] = "0073"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MIGRATION_ID = "0074"


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    uuid_col = sa.UUID(as_uuid=True) if is_pg else sa.String(36)

    inspector = sa.inspect(bind)
    if not inspector.has_table(TABLE):
        op.create_table(
            TABLE,
            sa.Column("id", uuid_col, primary_key=True),
            sa.Column("request_id", sa.String(length=255), nullable=False, unique=True),
            sa.Column(
                "tenant_id",
                uuid_col,
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("relay_state", sa.String(length=2048), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("idx_saml_request_cache_request", TABLE, ["request_id"])
        op.create_index("idx_saml_request_cache_expires", TABLE, ["expires_at"])

    tenant_columns = {col["name"] for col in inspector.get_columns("tenants")}
    if "domain_verified_at" not in tenant_columns:
        op.add_column(
            "tenants",
            sa.Column("domain_verified_at", sa.DateTime(timezone=True), nullable=True),
        )

    if not is_pg:
        # SQLite has no RLS; the generic suite creates the model directly.
        return

    strict_exec(
        MIGRATION_ID,
        bind,
        f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY;",
        context=f"RLS enable on {TABLE}",
    )
    strict_exec(
        MIGRATION_ID,
        bind,
        f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY;",
        context=f"RLS force on {TABLE}",
    )
    strict_exec(
        MIGRATION_ID,
        bind,
        f"""
    DO $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_policies
            WHERE policyname = '{POLICY}' AND tablename = '{TABLE}'
        ) THEN
            CREATE POLICY {POLICY} ON {TABLE} FOR ALL
            TO vaeloom_app, service_role, postgres
            USING ({_SCOPED_PREDICATE})
            WITH CHECK ({_SCOPED_PREDICATE});
        END IF;
    END $$;
    """,
        context=f"RLS policy on {TABLE}",
    )

    _assert_coverage(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(f"DROP POLICY IF EXISTS {POLICY} ON {TABLE};")
    op.drop_table(TABLE)
    inspector = sa.inspect(bind)
    tenant_columns = {col["name"] for col in inspector.get_columns("tenants")}
    if "domain_verified_at" in tenant_columns:
        op.drop_column("tenants", "domain_verified_at")


EXEMPT_TABLES = frozenset({"alembic_version"})


def _assert_coverage(bind) -> None:
    """Fail if this revision left any public table without forced RLS + policy."""
    tables = [
        row[0]
        for row in bind.execute(
            sa.text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
                "AND table_name NOT IN "
                f"({','.join(repr(t) for t in EXEMPT_TABLES)}) "
                "ORDER BY 1;"
            )
        ).fetchall()
    ]
    if not tables:
        raise RuntimeError(
            "0074 found no tables in the public schema. The migration chain did "
            "not run or targeted an empty database."
        )

    unprotected: list[str] = []
    unforced: list[str] = []
    policyless: list[str] = []
    for table in tables:
        flags = bind.execute(
            sa.text(
                "SELECT c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relname = :name;"
            ),
            {"name": table},
        ).fetchall()
        if not flags or flags[0][0] is not True:
            unprotected.append(table)
        elif flags[0][1] is not True:
            unforced.append(table)
        count = bind.execute(
            sa.text("SELECT count(*) FROM pg_policies WHERE tablename = :name;"),
            {"name": table},
        ).scalar()
        if not count:
            policyless.append(table)

    if unprotected or unforced or policyless:
        problems = []
        if unprotected:
            problems.append(f"RLS NOT enabled: {sorted(unprotected)}")
        if unforced:
            problems.append(f"RLS NOT forced: {sorted(unforced)}")
        if policyless:
            problems.append(f"No policy: {sorted(policyless)}")
        raise RuntimeError("0074 left incomplete RLS coverage: " + "; ".join(problems))
