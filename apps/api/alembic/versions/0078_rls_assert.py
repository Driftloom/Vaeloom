"""Assert the RLS posture the chain is supposed to have reached (A5.4).

Revision ID: 0078
Revises: 0077
Create Date: 2026-12-05

Why this exists
---------------
0060 asserted, at its own point in the chain, that every public table had RLS
and a policy. It could not assert the posture the enterprise work needs,
because the tables and policies it cares about did not exist yet: 0071--0074
added the workspace-invitation and SAML tables after it ran, and 0075--0077
changed six policies. An assertion that only ran once, in the middle of a
chain that keeps moving, is an assertion about the past.

This revision asserts the final state, and it raises rather than warns. A
migration that records "everything is fine" and exits 0 has changed nothing;
one that raises has stopped the deploy before the posture was believed.

The assertions
--------------
1. **No unconditional app-role grant on a tenant-bearing table.** For every
   public table that has a ``tenant_id`` column, no policy granted to
   ``vaeloom_app`` may be ``FOR ALL`` with ``USING (true)``. A narrower
   ``WITH CHECK (true)`` is not a violation: ``p_tenants_insert`` is a
   write-shape policy -- creating a tenant is how a tenant comes into
   existence -- and it does not widen a read.
2. **Coverage.** Every public table has RLS enabled *and forced* and at least
   one policy. A table with RLS and no policy denies every row, which reads
   exactly like a successful query returning nothing. This is the guard the
   chain has carried forward since 0066; 0078 carries it again because it is
   now the head.
3. **The tenant table is scoped.** ``p_tenants_select`` must exist and must
   not be unconditional; it must key on ``app.tenant_id`` or
   ``app.lookup_slug``. The plan calls this out specifically, because a
   production schema that differs from the repository is a drift finding.
4. **The scoped tables are scoped.** Each of the six tables 0077 acts on must
   have its ``p_<table>_app_scope`` policy, and that policy must key on
   ``app.tenant_id``.
5. **The report is complete.** Every scoped table has a row in the 0076
   backfill report. Rows that could not be attributed to a tenant are
   allowed -- "zero or explained" -- but a table with no report row means
   nobody looked, and that is a failure.

What this revision does not do
------------------------------
It does not enforce anything, and it has no state to roll back. The
downgrade is a no-op by design: the assertions describe the schema, and
removing the description does not change the schema.
"""

from __future__ import annotations

import importlib.util
import pathlib
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

REPORT_TABLE = "rls_scope_backfill_report"

revision: str = "0078"
down_revision: Union[str, None] = "0077"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MIGRATION_ID = "0078"

SCOPED_TABLES = (
    "evaluation_records",
    "model_registry",
    "policy_registry",
    "prompt_versions",
    "tool_registry",
)

RELAY_TABLES = ("outbox_events",)

#: Tables excluded from the coverage guard. Carried forward unchanged from
#: 0069 (which carries it from 0068, 0067 and 0066): ``alembic_version`` is
#: the migrator's own bookkeeping and is not part of the application schema.
EXEMPT_TABLES = frozenset({"alembic_version"})


def _load_strict_exec():
    path = pathlib.Path(__file__).resolve().parent.parent / "_strict_exec.py"
    spec = importlib.util.spec_from_file_location("alembic_strict_exec", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.strict_exec


strict_exec = _load_strict_exec()


def _tables_with_tenant_column(bind) -> list[str]:
    rows = bind.execute(
        sa.text(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'tenant_id' "
            "ORDER BY table_name;"
        )
    ).fetchall()
    return [row[0] for row in rows]


def _public_tables(bind) -> list[str]:
    rows = bind.execute(
        sa.text(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
            "ORDER BY table_name;"
        )
    ).fetchall()
    return [row[0] for row in rows]


def _assert_no_unconditional_app_grant(bind) -> list[str]:
    """Assertion 1."""
    rows = bind.execute(
        sa.text(
            "SELECT p.tablename, p.policyname "
            "FROM pg_policies p "
            "JOIN information_schema.columns c "
            "  ON c.table_schema = p.schemaname "
            " AND c.table_name = p.tablename "
            " AND c.column_name = 'tenant_id' "
            "WHERE p.schemaname = 'public' "
            "  AND 'vaeloom_app' = ANY(p.roles) "
            "  AND p.cmd = 'ALL' "
            "  AND lower(btrim(p.qual)) = 'true' "
            "ORDER BY p.tablename, p.policyname;"
        )
    ).fetchall()
    offenders = [f"{row[0]}.{row[1]}" for row in rows]
    if offenders:
        raise RuntimeError(
            "A5.4 assertion failed: the application role still holds an "
            "unconditional (USING true) grant on tenant-bearing tables: "
            + ", ".join(offenders)
            + ". A permissive policy is OR-ed with every other policy on the "
            "table, so this defeats the scoped ones."
        )
    return offenders


def _assert_tenant_policy_scoped(bind) -> str:
    """Assertion 3."""
    row = bind.execute(
        sa.text(
            "SELECT COALESCE(qual, ''), COALESCE(with_check, '') "
            "FROM pg_policies "
            "WHERE schemaname = 'public' AND tablename = 'tenants' "
            "  AND policyname = 'p_tenants_select';"
        )
    ).fetchone()
    if row is None:
        raise RuntimeError(
            "A5.4 assertion failed: p_tenants_select does not exist. The "
            "tenant table must not be readable across tenants; a missing "
            "policy means the table denies every read instead."
        )
    qual = row[0] or ""
    if qual.strip().lower() == "true":
        raise RuntimeError(
            "A5.4 assertion failed: p_tenants_select is unconditional. Every "
            "tenant can read every other tenant."
        )
    if "app.tenant_id" not in qual and "app.lookup_slug" not in qual:
        raise RuntimeError(
            "A5.4 assertion failed: p_tenants_select does not key on "
            "app.tenant_id or app.lookup_slug: " + qual[:200]
        )
    return qual


def _assert_scoped_tables_scoped(bind) -> list[str]:
    """Assertion 4."""
    offenders: list[str] = []
    for table in SCOPED_TABLES + RELAY_TABLES:
        row = bind.execute(
            sa.text(
                "SELECT COALESCE(qual, '') FROM pg_policies "
                "WHERE schemaname = 'public' AND tablename = :table "
                "  AND policyname = :policy;"
            ),
            {"table": table, "policy": f"p_{table}_app_scope"},
        ).fetchone()
        if row is None:
            offenders.append(f"{table}: p_{table}_app_scope is missing")
            continue
        qual = row[0] or ""
        if "app.tenant_id" not in qual:
            offenders.append(f"{table}: p_{table}_app_scope does not key on app.tenant_id")
    if offenders:
        raise RuntimeError(
            "A5.4 assertion failed: scoped tables are not scoped: "
            + "; ".join(offenders)
        )
    return offenders


def _assert_report_complete(bind) -> list[str]:
    """Assertion 5."""
    reported = set()
    if bind.execute(
        sa.text(
            "SELECT to_regclass('public.rls_scope_backfill_report') IS NOT NULL;"
        )
    ).fetchone()[0]:
        rows = bind.execute(
            sa.text(f"SELECT table_name FROM public.{REPORT_TABLE};")
        ).fetchall()
        reported = {row[0] for row in rows}
    missing = [table for table in SCOPED_TABLES + RELAY_TABLES if table not in reported]
    if missing:
        raise RuntimeError(
            "A5.4 assertion failed: no backfill report row for: "
            + ", ".join(missing)
            + ". A table with no report row means nobody checked whether its "
            "rows carry a tenant scope."
        )
    return sorted(reported)


def _assert_chain_coverage(bind) -> None:
    """Re-run the end-state guard, because 0066 is no longer terminal.

    Carried forward unchanged from 0069, which carries it from 0068, 0067 and
    0066. Each appended revision moves the guard one step earlier in the
    chain, where it can no longer observe the newest change. Repeating it here
    is what stops this migration -- or 0075, 0076 or 0077 -- altering RLS and
    leaving a table unprotected with nothing downstream to notice.

    The wording is the chain's established sentinel ("Migration chain finished
    with incomplete RLS coverage") because
    ``tests/test_migration_chain_pg.py::test_head_includes_the_rls_coverage_guard``
    asserts that the head migration carries it. A differently-worded guard
    would be a guard the chain's own test cannot see.
    """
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
            "0078 found no tables in the public schema. Either the chain did "
            "not run or it targeted a different database. Refusing to pass."
        )

    unprotected: list[str] = []
    unforced: list[str] = []
    policyless: list[str] = []

    for table in tables:
        rls = bind.execute(
            sa.text(
                "SELECT c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                f"WHERE n.nspname = 'public' AND c.relname = '{table}';"
            )
        ).fetchall()
        if not rls or rls[0][0] is not True:
            unprotected.append(table)
        elif rls[0][1] is not True:
            unforced.append(table)

        count = bind.execute(
            sa.text(f"SELECT count(*) FROM pg_policies WHERE tablename = '{table}';")
        ).fetchall()
        if not count or count[0][0] == 0:
            policyless.append(table)

    if unprotected or unforced or policyless:
        problems = []
        if unprotected:
            problems.append(
                f"row-level security NOT enabled on {len(unprotected)} table(s): "
                f"{sorted(unprotected)}"
            )
        if unforced:
            problems.append(
                f"row-level security NOT FORCED on {len(unforced)} table(s): "
                f"{sorted(unforced)}"
            )
        if policyless:
            problems.append(
                f"no RLS policy on {len(policyless)} table(s): {sorted(policyless)}"
            )
        raise RuntimeError(
            "Migration chain finished with incomplete RLS coverage.\n  - "
            + "\n  - ".join(problems)
        )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    _assert_no_unconditional_app_grant(bind)
    _assert_chain_coverage(bind)
    _assert_tenant_policy_scoped(bind)
    _assert_scoped_tables_scoped(bind)
    reported = _assert_report_complete(bind)

    tenant_bearing = _tables_with_tenant_column(bind)
    public_tables = _public_tables(bind)
    print(
        "[0078] A5.4 assertions passed: "
        f"{len(public_tables)} public tables covered, "
        f"{len(tenant_bearing)} tenant-bearing tables with no unconditional "
        f"app grant, backfill report rows={reported}"
    )


def downgrade() -> None:
    # Assertions only. There is no state to reverse, and pretending otherwise
    # by dropping policies here would undo 0077 on the way down.
    return
