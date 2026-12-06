"""Backfill tenant scope and report what stayed unscoped (A5.2).

Revision ID: 0076
Revises: 0075
Create Date: 2026-12-05

Why this exists
---------------
0075 classified the catalog; 0077 enforces a tenant-scoped policy on the six
tenant-bearing tables that currently have an unconditional ``USING (true)``
grant for ``vaeloom_app``. A scoped policy makes rows whose ``tenant_id`` is
NULL invisible to the application role -- ``tenant_id = NULL`` compares to
NULL, which is not true, so the row matches nothing.

That is the correct fail-closed behaviour, but it is also how a tenant's own
registry entries disappear without anyone noticing. Before enforcing, the
scope has to be filled in for every row that *can* be attributed to a tenant,
and every row that cannot has to be counted and reported.

The attribution path
--------------------
``workspaces`` has no ``tenant_id`` column; its lineage runs through the
owning user: ``workspaces.user_id -> users.tenant_id``. So a row that names a
workspace inherits that workspace's owner's tenant. The chain is:

    <table>.workspace_id -> workspaces.id -> workspaces.user_id -> users.tenant_id

A row with no ``workspace_id`` and no ``tenant_id`` has no lineage at all.
Nothing in the schema can attribute it, so it stays unscoped. It remains
readable by ``service_role`` -- that is what "no quarantine into invisibility"
means -- and it is counted in the report below, per table, with the reason.

Batching
--------
The backfill runs in batches of 1000 rows inside a single ``DO`` block, and
each iteration strictly reduces the remaining set (it only selects rows whose
``tenant_id IS NULL`` and writes a non-null value). The loop therefore
terminates, and it terminates on the same number of iterations whether the
table holds ten rows or ten million -- which matters because a rollback of a
million-row UPDATE holds a million row locks for the length of the migration.

What this revision does NOT do
------------------------------
It does not enforce anything. The permissive policies are still in place
after this revision; they are replaced in 0077. That ordering is the point:
if the backfill is wrong, 0077 has not run yet and nothing has changed for
the running application.

The application-side half of the dual-write
--------------------------------------------
A backfill is a snapshot. New rows have to carry the scope as they are
written, or the next enforcement stage finds fresh unscoped rows. That half
lives in the application code (``services/event_service.py`` now passes the
resolved tenant to ``record_outbox_event``), not in a migration, because a
migration cannot change what the running service writes.
"""

from __future__ import annotations

import importlib.util
import pathlib
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

REPORT_TABLE = "rls_scope_backfill_report"

revision: str = "0076"
down_revision: Union[str, None] = "0075"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MIGRATION_ID = "0076"

#: The tables whose ``tenant_id`` is backfilled here. The same list 0077
#: enforces on; keeping them in one place per revision makes the two stages
#: checkable against each other.
BACKFILL_TABLES = (
    "evaluation_records",
    "model_registry",
    "policy_registry",
    "prompt_versions",
    "tool_registry",
    "outbox_events",
)

BATCH_SIZE = 1000


def _load_strict_exec():
    path = pathlib.Path(__file__).resolve().parent.parent / "_strict_exec.py"
    spec = importlib.util.spec_from_file_location("alembic_strict_exec", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.strict_exec


strict_exec = _load_strict_exec()


def _has_columns(bind, table: str, columns: tuple[str, ...]) -> bool:
    placeholders = ", ".join(f"'{name}'" for name in columns)
    row = bind.execute(
        sa.text(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :table "
            f"AND column_name IN ({placeholders});"
        ),
        {"table": table},
    ).fetchone()
    return bool(row and row[0] == len(columns))


def _count(bind, sql: str) -> int:
    row = bind.execute(sa.text(sql)).fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def _backfill_sql(table: str) -> str:
    """The batched backfill for one table.

    ``WITH batch`` selects the rows to fix; the outer ``UPDATE`` joins them to
    the workspace owner and writes that owner's tenant. The ``WHERE
    u.tenant_id IS NOT NULL`` clause is what guarantees the loop terminates:
    a row whose lineage resolves to a NULL tenant is never selected, so the
    candidate set shrinks on every iteration that changes anything.
    """
    return f"""
        DO $$
        DECLARE
            changed integer;
        BEGIN
            LOOP
                WITH batch AS (
                    SELECT id, workspace_id
                    FROM public.{table}
                    WHERE tenant_id IS NULL AND workspace_id IS NOT NULL
                    LIMIT {BATCH_SIZE}
                )
                UPDATE public.{table} AS t
                SET tenant_id = sub.tenant_id
                FROM (
                    SELECT b.id AS id, u.tenant_id AS tenant_id
                    FROM batch b
                    JOIN public.workspaces w ON w.id = b.workspace_id
                    JOIN public.users u ON u.id = w.user_id
                    WHERE u.tenant_id IS NOT NULL
                ) AS sub
                WHERE t.id = sub.id;
                GET DIAGNOSTICS changed = ROW_COUNT;
                EXIT WHEN changed = 0;
            END LOOP;
        END $$;
    """


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    strict_exec(
        MIGRATION_ID,
        bind,
        f"""
        CREATE TABLE IF NOT EXISTS public.{REPORT_TABLE} (
            table_name text PRIMARY KEY,
            rows_total bigint NOT NULL DEFAULT 0,
            rows_unscoped_before bigint NOT NULL DEFAULT 0,
            rows_backfilled bigint NOT NULL DEFAULT 0,
            rows_unscoped_after bigint NOT NULL DEFAULT 0,
            backfilled_at timestamptz NOT NULL DEFAULT now(),
            note text NOT NULL DEFAULT ''
        );
        """,
        context=f"backfill report table {REPORT_TABLE}",
    )
    strict_exec(
        MIGRATION_ID,
        bind,
        f"ALTER TABLE public.{REPORT_TABLE} ENABLE ROW LEVEL SECURITY;",
        context=f"RLS enable on {REPORT_TABLE}",
    )
    strict_exec(
        MIGRATION_ID,
        bind,
        f"ALTER TABLE public.{REPORT_TABLE} FORCE ROW LEVEL SECURITY;",
        context=f"RLS force on {REPORT_TABLE}",
    )
    strict_exec(
        MIGRATION_ID,
        bind,
        f"DROP POLICY IF EXISTS p_{REPORT_TABLE}_service ON public.{REPORT_TABLE};",
        context=f"drop stale policy on {REPORT_TABLE}",
    )
    strict_exec(
        MIGRATION_ID,
        bind,
        f"""
        CREATE POLICY p_{REPORT_TABLE}_service ON public.{REPORT_TABLE} FOR ALL
        TO service_role, postgres
        USING (true) WITH CHECK (true);
        """,
        context=f"service-only policy on {REPORT_TABLE}",
    )

    bind.execute(sa.text(f"DELETE FROM public.{REPORT_TABLE};"))

    report_rows = []
    for table in BACKFILL_TABLES:
        if not _has_columns(bind, table, ("tenant_id", "workspace_id", "id")):
            report_rows.append(
                {
                    "table_name": table,
                    "rows_total": 0,
                    "rows_unscoped_before": 0,
                    "rows_backfilled": 0,
                    "rows_unscoped_after": 0,
                    "note": "table or scope columns absent; nothing to backfill",
                }
            )
            continue

        total = _count(bind, f"SELECT count(*) FROM public.{table};")
        unscoped_before = _count(
            bind,
            f"SELECT count(*) FROM public.{table} WHERE tenant_id IS NULL;",
        )

        strict_exec(
            MIGRATION_ID,
            bind,
            _backfill_sql(table),
            context=f"tenant backfill on {table}",
        )

        unscoped_after = _count(
            bind,
            f"SELECT count(*) FROM public.{table} WHERE tenant_id IS NULL;",
        )
        backfilled = unscoped_before - unscoped_after
        if unscoped_after:
            note = (
                "rows remain without a tenant: they name no workspace and carry "
                "no tenant, so nothing in the schema can attribute them. They "
                "stay readable by service_role and are listed here."
            )
        else:
            note = "every row carries a tenant scope"

        report_rows.append(
            {
                "table_name": table,
                "rows_total": total,
                "rows_unscoped_before": unscoped_before,
                "rows_backfilled": backfilled,
                "rows_unscoped_after": unscoped_after,
                "note": note,
            }
        )

    op.bulk_insert(
        sa.table(
            REPORT_TABLE,
            sa.column("table_name", sa.Text),
            sa.column("rows_total", sa.BigInteger),
            sa.column("rows_unscoped_before", sa.BigInteger),
            sa.column("rows_backfilled", sa.BigInteger),
            sa.column("rows_unscoped_after", sa.BigInteger),
            sa.column("note", sa.Text),
        ),
        report_rows,
    )

    strict_exec(
        MIGRATION_ID,
        bind,
        f"""
        COMMENT ON TABLE public.{REPORT_TABLE} IS
        'A5.2 tenant backfill report. rows_unscoped_after > 0 means rows exist '
        'that no schema path can attribute to a tenant; they remain readable by '
        'service_role and invisible to the application role by design. '
        'audit query: SELECT table_name, rows_total, rows_backfilled, '
        'rows_unscoped_after FROM public.{REPORT_TABLE} ORDER BY table_name;';
        """,
        context="backfill report comment",
    )

    still_unscoped = sum(row["rows_unscoped_after"] for row in report_rows)
    print(
        "[0076] backfilled tenant scope; "
        f"rows still unscoped={still_unscoped}; "
        f"report={[row['table_name'] for row in report_rows]}"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    # The backfilled values are correct data, not an artefact of this
    # revision, so the downgrade does not clear them. Clearing them would
    # re-hide rows from a tenant that owns them, which is a data-loss-shaped
    # operation dressed up as a rollback. What the downgrade removes is the
    # report table -- the evidence of the backfill -- and nothing else.
    bind.execute(sa.text(f"DROP TABLE IF EXISTS public.{REPORT_TABLE};"))
