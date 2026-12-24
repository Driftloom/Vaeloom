"""Tenant-scoped workspace invitations (0072).

Revision ID: 0072
Revises: 0071
Create Date: 2026-12-05

Why this exists
---------------
``POST /workspaces/{id}/invites`` used to resolve an existing account by global
email and insert a ``workspace_users`` row directly, swallowing every failure
and always returning ``201 {"status": "invited"}``. Nothing was recorded, no
email was sent, a cross-tenant target silently gained a membership, and an
invitee without an account got nothing at all.

This revision creates the durable invitation record the endpoint now writes:

* ``token_hash`` (SHA-256 of the emailed bearer token), never the raw token;
* ``expires_at`` and ``status`` so acceptance is single-use and time-bounded;
* ``tenant_id`` carried explicitly so a cross-tenant invitation can be
  rejected without joining through the workspace owner.

RLS
---
The table is forced-RLS like every other public table (0066). Its policy is
token-hash *or* tenant scoped: acceptance is the one legitimate path where a
caller must read a row before their tenant context is known. A second policy
on ``workspace_users`` lets an authenticated invitee insert **their own**
membership, and only while an accepted invitation for that workspace, tenant,
and email exists. A third policy on ``workspaces`` admits exactly the invited
workspace to a signup that presents its token, because the new account has no
membership row yet. The owner-only write policies are untouched.

Downgrade drops the added policy and the table. It is data-destructive by
design: the table did not exist before this revision.
"""

from __future__ import annotations

import importlib.util
import pathlib
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

TABLE = "workspace_invitations"
POLICY = "p_workspace_invitations_scoped"
ACCEPT_POLICY = "p_workspace_users_accept_invite"
WORKSPACE_ACCEPT_POLICY = "p_workspaces_accept_invite"


def _load_strict_exec():
    path = pathlib.Path(__file__).resolve().parent.parent / "_strict_exec.py"
    spec = importlib.util.spec_from_file_location("alembic_strict_exec", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.strict_exec


strict_exec = _load_strict_exec()

revision: str = "0072"
down_revision: Union[str, None] = "0071"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MIGRATION_ID = "0072"

_SCOPED_PREDICATE = """
                token_hash = NULLIF(current_setting('app.lookup_token_hash', true), '')
                OR tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
"""

_ACCEPT_PREDICATE = """
                EXISTS (
                    SELECT 1
                    FROM public.workspace_invitations i
                    WHERE i.workspace_id = workspace_users.workspace_id
                      AND i.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
                      AND i.status = 'accepted'
                      AND lower(i.email) = (
                          SELECT lower(u.email)
                          FROM public.users u
                          WHERE u.id::text = NULLIF(current_setting('app.user_id', true), '')
                      )
                )
"""

# Signup through an invitation must read the invited workspace before the new
# account has a membership row. ``p_workspaces_select`` only admits the owner
# or an existing member, so this policy admits exactly the workspace whose
# invitation token is presented — and nothing else.
_WORKSPACE_ACCEPT_PREDICATE = """
                EXISTS (
                    SELECT 1
                    FROM public.workspace_invitations i
                    WHERE i.workspace_id = workspaces.id
                      AND i.token_hash = NULLIF(current_setting('app.lookup_token_hash', true), '')
                      AND i.status IN ('pending', 'accepted')
                )
"""


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    uuid_col = sa.UUID(as_uuid=True) if is_pg else sa.String(36)

    inspector = sa.inspect(bind)
    if not inspector.has_table(TABLE):
        op.create_table(
            TABLE,
            sa.Column("id", uuid_col, primary_key=True),
            sa.Column(
                "workspace_id",
                uuid_col,
                sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "tenant_id",
                uuid_col,
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("email", sa.String(length=255), nullable=False),
            sa.Column("role", sa.String(length=20), nullable=False, server_default="member"),
            sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
            sa.Column(
                "invited_by",
                uuid_col,
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
            ),
        )
        op.create_index("idx_workspace_invitations_workspace", TABLE, ["workspace_id"])
        op.create_index("idx_workspace_invitations_tenant", TABLE, ["tenant_id"])
        op.create_index("idx_workspace_invitations_email", TABLE, ["email"])
        op.create_index("idx_workspace_invitations_token", TABLE, ["token_hash"])
        # One live invitation per (workspace, address). A partial index keeps
        # expired/revoked/accepted history from blocking a re-invite.
        op.create_index(
            "uq_workspace_invitations_pending",
            TABLE,
            ["workspace_id", "email"],
            unique=True,
            postgresql_where=sa.text("status = 'pending'"),
            sqlite_where=sa.text("status = 'pending'"),
        )

    if not is_pg:
        # SQLite has no RLS. The suite relies on application-layer scoping; the
        # CI workflow runs this revision against real PostgreSQL.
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
    strict_exec(
        MIGRATION_ID,
        bind,
        f"""
    DO $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_policies
            WHERE policyname = '{ACCEPT_POLICY}' AND tablename = 'workspace_users'
        ) THEN
            CREATE POLICY {ACCEPT_POLICY} ON public.workspace_users FOR INSERT
            TO vaeloom_app, service_role, postgres
            WITH CHECK ({_ACCEPT_PREDICATE});
        END IF;
    END $$;
    """,
        context="RLS policy for invitation acceptance on workspace_users",
    )
    strict_exec(
        MIGRATION_ID,
        bind,
        f"""
    DO $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_policies
            WHERE policyname = '{WORKSPACE_ACCEPT_POLICY}' AND tablename = 'workspaces'
        ) THEN
            CREATE POLICY {WORKSPACE_ACCEPT_POLICY} ON public.workspaces FOR SELECT
            TO vaeloom_app, service_role, postgres
            USING ({_WORKSPACE_ACCEPT_PREDICATE});
        END IF;
    END $$;
    """,
        context="RLS policy for invitation-scoped workspace reads",
    )

    _assert_coverage(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(f"DROP POLICY IF EXISTS {WORKSPACE_ACCEPT_POLICY} ON public.workspaces;")
        op.execute(f"DROP POLICY IF EXISTS {ACCEPT_POLICY} ON public.workspace_users;")
        op.execute(f"DROP POLICY IF EXISTS {POLICY} ON {TABLE};")
    op.drop_table(TABLE)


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
            "0072 found no tables in the public schema. The migration chain did "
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
        raise RuntimeError("0072 left incomplete RLS coverage: " + "; ".join(problems))
