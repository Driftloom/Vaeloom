"""Classify every public table's RLS exposure (A5.1).

Revision ID: 0075
Revises: 0074
Create Date: 2026-12-05

Why this exists
---------------
The security question about a table is not "does it have RLS?" -- every public
table does, since 0066 forced it -- but "does some permissive policy make the
scoped policies irrelevant for the role the application connects as?".

PostgreSQL combines permissive policies with OR. One ``USING (true)`` grant
covering ``vaeloom_app`` therefore defeats every narrower policy on that table
for that role. Measured against a real PostgreSQL 16 database with the whole
chain applied (migration head 0074), eighteen tables carried exactly such a
grant, and six of them were tenant-bearing: ``evaluation_records``,
``model_registry``, ``policy_registry``, ``prompt_versions``, ``tool_registry``
and ``outbox_events``.

The six already had *narrower* policies -- ``p_<table>_tenant_isolation`` --
but those were granted ``TO authenticated``, a role the application does not
connect as. The application connects as ``vaeloom_app`` (confirmed in
``docs/security/RLS-SERVICE-POLICY-EXPOSURE.md`` and in the live role list),
so for the application role the narrow policy did not exist and the
unconditional grant was the whole isolation boundary. It was not a boundary.

This revision does not change a single policy. It answers the question
definitively and records the answer, so the enforcement stage (0077) and the
assertion stage (0078) act on a reviewed list instead of on an assumption:

* the catalog, not ``Base.metadata``, is the source of truth. The ORM model is
  not the database -- 0054 exists because they diverged;
* every public table is classified into exactly one category;
* the classification is persisted in ``public.rls_scope_classification``, so a
  later operator can read what was decided rather than re-derive it;
* missing indexes on scope columns are created and recorded in
  ``public.rls_scope_indexes_created``, because a policy that filters on a
  column with no index turns every tenant-scoped read into a table scan -- and
  a security fix that quietly becomes a latency incident is still an
  incident.

The categories
--------------
``scoped``
    Has a tenant/workspace scope AND a request-path consumer. The app role's
    policy on such a table must be scoped. This is the set 0077 enforces.
``relay``
    Has a scope, but its consumer is a cross-tenant background relay rather
    than a request. ``outbox_events`` is the transactional outbox: the relay
    claims due events across every tenant, so a plain tenant-scoped policy
    would silently stall the outbox rather than isolate it.
``public_by_design``
    Deliberately readable without a tenant. The marketplace is a public
    catalogue by definition.
``scopeless``
    Operational plumbing with no tenant lineage at all -- no tenant column, no
    workspace column, no foreign key that could supply one. Adding a scope
    column that nothing populates would be decoration, not isolation, so the
    app role keeps its access and the table is listed as accepted risk. The
    call-site audit is recorded in the note.
``infrastructure``
    Global registries and bookkeeping tables with no tenant dimension at all.

Note on the scopeless category
------------------------------
The plan calls for "scopeless infrastructure [to stay] service-only". The
call-site audit says otherwise for most of them, and the plan's own rule --
"the app role loses access to that table only after the call-site audit proves
the app no longer needs it" -- governs. The audit found live application
call sites for ``agent_schedules`` (background daemon poller), ``event_subscriptions``
(``services/event_service.py``), ``memory_taxonomy_ledger``
(``services/memory_service.py``) and the rest. Stripping ``vaeloom_app`` from
those tables would be the 0054 outage again, under a different name. They stay
as they are, recorded as accepted risk, with the audit result in the note.

Downgrade drops the classification tables and the indexes this revision
created -- and only those, by name, read back from the table that recorded
them. It does not attempt to reverse the backfill performed by 0076, because
a backfilled ``tenant_id`` is correct data, not an artefact.
"""

from __future__ import annotations

import importlib.util
import pathlib
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

CLASSIFICATION_TABLE = "rls_scope_classification"
CREATED_INDEX_TABLE = "rls_scope_indexes_created"

revision: str = "0075"
down_revision: Union[str, None] = "0074"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MIGRATION_ID = "0075"

#: Columns that can carry a tenant/workspace scope.
SCOPE_COLUMNS = ("tenant_id", "workspace_id", "user_id")

#: Reviewed exceptions to the default classification. Frozen here on purpose:
#: the whole point of this revision is that the enforcement stage acts on a
#: list a human reviewed, not on one the migration re-derives and quietly
#: changes.
PUBLIC_BY_DESIGN = ("marketplace_listings", "marketplace_reviews")
RELAY_OPERATED = ("outbox_events",)
INFRASTRUCTURE = ("alembic_version", "memory_type_packs")
SCOPELESS = (
    "agent_schedules",
    "dead_letter_events",
    "event_subscriptions",
    "job_executions",
    "memory_taxonomy_ledger",
    "notification_device_tokens",
    "notification_templates",
    "plugin_executions",
)

EXEMPT_TABLES = frozenset({"alembic_version"})

#: Why each scopeless table keeps its app-role access. Each entry names the
#: live call site, so "we checked" is a statement a reviewer can verify rather
#: than an assertion.
SCOPELESS_CALL_SITES = {
    "agent_schedules": "background_daemon.py poller + agent_service.schedule_agent",
    "dead_letter_events": "written by the event relay's failure path",
    "event_subscriptions": "services/event_service.py subscribe/list",
    "job_executions": "routers/scheduler.py execution history",
    "memory_taxonomy_ledger": "services/memory_service.py taxonomy writes",
    "notification_device_tokens": "push notification registration",
    "notification_templates": "notification rendering",
    "plugin_executions": "plugin run history",
}

#: The tenant-bearing tables 0077 scopes. Listed explicitly rather than
#: derived, because "every table that has a tenant_id" is not the same set:
#: ``users``, ``events``, ``documents``, ``memories`` and the rest already
#: carry a correct scoped policy, and re-deriving the set would rewrite
#: policies that are already right.
SCOPED_TABLES = (
    "evaluation_records",
    "model_registry",
    "policy_registry",
    "prompt_versions",
    "tool_registry",
)

#: Tables whose app-role access is deliberately cross-tenant.
RELAY_TABLES = ("outbox_events",)


def _load_strict_exec():
    path = pathlib.Path(__file__).resolve().parent.parent / "_strict_exec.py"
    spec = importlib.util.spec_from_file_location("alembic_strict_exec", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.strict_exec


strict_exec = _load_strict_exec()


def _public_tables(bind) -> list[str]:
    rows = bind.execute(
        sa.text(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
            "ORDER BY table_name;"
        )
    ).fetchall()
    return [row[0] for row in rows]


def _scope_columns_for(bind, table: str) -> list[str]:
    """The scope columns a table actually has, read from the catalog.

    The column list is a frozen constant spliced into the statement rather
    than bound as a parameter: ``= ANY(:list)`` needs an array-typed bind
    parameter, and the asyncpg driver will not infer one for a ``text()``
    statement -- it raises at execution time with a type error that has
    nothing to do with the migration's intent.
    """
    columns = ", ".join(f"'{name}'" for name in SCOPE_COLUMNS)
    rows = bind.execute(
        sa.text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :table "
            f"AND column_name IN ({columns}) ORDER BY column_name;"
        ),
        {"table": table},
    ).fetchall()
    return [row[0] for row in rows]


def _app_policies_for(bind, table: str) -> list[dict]:
    rows = bind.execute(
        sa.text(
            "SELECT policyname, cmd, COALESCE(qual, '') AS qual, "
            "       COALESCE(with_check, '') AS with_check "
            "FROM pg_policies "
            "WHERE schemaname = 'public' AND tablename = :table "
            "  AND 'vaeloom_app' = ANY(roles) "
            "ORDER BY policyname;"
        ),
        {"table": table},
    ).fetchall()
    return [
        {
            "name": row[0],
            "cmd": row[1],
            "qual": row[2],
            "with_check": row[3],
        }
        for row in rows
    ]


def _has_unconditional(policies: list[dict]) -> bool:
    """True when any app-role policy grants the whole table unconditionally.

    ``FOR ALL`` with ``USING (true)`` is the dangerous shape. A policy whose
    ``WITH CHECK`` is ``true`` but whose ``USING`` is scoped is a write-shape
    policy (``p_tenants_insert`` is the legitimate example: creating a tenant
    is how a tenant comes into existence), and it does not widen reads.
    """
    for policy in policies:
        if policy["cmd"] != "ALL":
            continue
        if policy["qual"].strip().lower() == "true":
            return True
    return False


def _leading_indexed_columns(bind, table: str) -> set[str]:
    """Columns that are the *leading* column of some index.

    A leading column is what a tenant-scoped predicate can use as an index
    seek; a trailing column of a composite index cannot.
    """
    rows = bind.execute(
        sa.text(
            "SELECT a.attname AS column_name "
            "FROM pg_class t "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "JOIN pg_index i ON i.indrelid = t.oid "
            "JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = i.indkey[0] "
            "WHERE n.nspname = 'public' AND t.relname = :table;"
        ),
        {"table": table},
    ).fetchall()
    return {row[0] for row in rows}


def _categorise(table: str, scope_columns: list[str]) -> str:
    if table in PUBLIC_BY_DESIGN:
        return "public_by_design"
    if table in RELAY_OPERATED:
        return "relay"
    if table in INFRASTRUCTURE:
        return "infrastructure"
    if table in SCOPELESS:
        return "scopeless"
    if scope_columns:
        return "scoped"
    # A table with no scope column and no reviewed classification is not
    # silently treated as scopeless: it is recorded as such *and* the note
    # says the reviewed lists did not cover it, so 0078 can flag the drift.
    return "scopeless"


def _note_for(table: str, category: str) -> str:
    if category == "relay":
        return (
            "cross-tenant background relay consumes this table; the policy "
            "grants the relay an explicit opt-in, not an unconditional read"
        )
    if category == "public_by_design":
        return "public catalogue by design"
    if category == "scopeless":
        call_site = SCOPELESS_CALL_SITES.get(table, "no reviewed call site recorded")
        return (
            "no tenant lineage; app access retained as accepted risk -- "
            f"live call site: {call_site}"
        )
    if category == "infrastructure":
        return "global registry with no tenant dimension"
    return ""


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        # SQLite has no RLS, no policies and no catalog to classify. The CI
        # workflow runs this revision against real PostgreSQL.
        return

    strict_exec(
        MIGRATION_ID,
        bind,
        f"""
        CREATE TABLE IF NOT EXISTS public.{CLASSIFICATION_TABLE} (
            table_name text PRIMARY KEY,
            category text NOT NULL,
            scope_columns text NOT NULL DEFAULT '',
            has_app_unconditional_policy boolean NOT NULL DEFAULT false,
            app_policy_names text NOT NULL DEFAULT '',
            note text NOT NULL DEFAULT ''
        );
        """,
        context=f"classification table {CLASSIFICATION_TABLE}",
    )
    strict_exec(
        MIGRATION_ID,
        bind,
        f"""
        CREATE TABLE IF NOT EXISTS public.{CREATED_INDEX_TABLE} (
            index_name text PRIMARY KEY,
            table_name text NOT NULL,
            column_name text NOT NULL,
            created_by text NOT NULL
        );
        """,
        context=f"created-index ledger {CREATED_INDEX_TABLE}",
    )
    for table in (CLASSIFICATION_TABLE, CREATED_INDEX_TABLE):
        strict_exec(
            MIGRATION_ID,
            bind,
            f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;",
            context=f"RLS enable on {table}",
        )
        strict_exec(
            MIGRATION_ID,
            bind,
            f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;",
            context=f"RLS force on {table}",
        )
        strict_exec(
            MIGRATION_ID,
            bind,
            f"DROP POLICY IF EXISTS p_{table}_service ON public.{table};",
            context=f"drop stale policy on {table}",
        )
        strict_exec(
            MIGRATION_ID,
            bind,
            f"""
            CREATE POLICY p_{table}_service ON public.{table} FOR ALL
            TO service_role, postgres
            USING (true) WITH CHECK (true);
            """,
            context=f"service-only policy on {table}",
        )

    # Missing indexes on the scope columns of the scoped tables. A tenant
    # predicate that cannot seek turns every scoped read into a table scan.
    created_indexes: list[tuple[str, str, str]] = []
    for table in _public_tables(bind):
        scope_columns = _scope_columns_for(bind, table)
        if not scope_columns:
            continue
        leading = _leading_indexed_columns(bind, table)
        for column in scope_columns:
            if column in leading:
                continue
            index_name = f"idx_{table}_{column}"
            strict_exec(
                MIGRATION_ID,
                bind,
                f"CREATE INDEX IF NOT EXISTS {index_name} "
                f"ON public.{table} ({column});",
                context=f"scope index on {table}.{column}",
            )
            created_indexes.append((index_name, table, column))

    if created_indexes:
        op.bulk_insert(
            sa.table(
                CREATED_INDEX_TABLE,
                sa.column("index_name", sa.Text),
                sa.column("table_name", sa.Text),
                sa.column("column_name", sa.Text),
                sa.column("created_by", sa.Text),
            ),
            [
                {
                    "index_name": name,
                    "table_name": table,
                    "column_name": column,
                    "created_by": MIGRATION_ID,
                }
                for name, table, column in created_indexes
            ],
        )

    # Classify from the catalog.
    rows = []
    for table in _public_tables(bind):
        if table in EXEMPT_TABLES:
            continue
        scope_columns = _scope_columns_for(bind, table)
        policies = _app_policies_for(bind, table)
        category = _categorise(table, scope_columns)
        rows.append(
            {
                "table_name": table,
                "category": category,
                "scope_columns": ",".join(scope_columns),
                "has_app_unconditional_policy": _has_unconditional(policies),
                "app_policy_names": ",".join(policy["name"] for policy in policies),
                "note": _note_for(table, category),
            }
        )

    bind.execute(sa.text(f"DELETE FROM public.{CLASSIFICATION_TABLE};"))
    op.bulk_insert(
        sa.table(
            CLASSIFICATION_TABLE,
            sa.column("table_name", sa.Text),
            sa.column("category", sa.Text),
            sa.column("scope_columns", sa.Text),
            sa.column("has_app_unconditional_policy", sa.Boolean),
            sa.column("app_policy_names", sa.Text),
            sa.column("note", sa.Text),
        ),
        rows,
    )

    scoped = sorted(r["table_name"] for r in rows if r["category"] == "scoped")
    unconditional = sorted(
        r["table_name"] for r in rows if r["has_app_unconditional_policy"]
    )
    strict_exec(
        MIGRATION_ID,
        bind,
        f"""
        COMMENT ON TABLE public.{CLASSIFICATION_TABLE} IS
        'A5.1 RLS exposure classification, read from pg_catalog at migration time. '
        'categories: scoped | relay | public_by_design | scopeless | infrastructure. '
        'scoped and relay tables are enforced in 0077 and asserted in 0078. '
        'audit query: SELECT table_name, category, app_policy_names, '
        'has_app_unconditional_policy FROM public.{CLASSIFICATION_TABLE} '
        'ORDER BY category, table_name;';
        """,
        context="classification comment",
    )
    print(
        "[0075] classified "
        f"{len(rows)} public tables; scoped={scoped}; "
        f"app-unconditional={unconditional}; indexes created="
        f"{[name for name, _, _ in created_indexes]}"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    # The indexes this revision created are named after the table and the
    # column, so they are dropped explicitly rather than by pattern: a
    # pattern would also drop an index an operator added on purpose. The
    # ledger table records exactly which ones this revision made.
    rows = bind.execute(
        sa.text(
            f"SELECT index_name FROM public.{CREATED_INDEX_TABLE} "
            "WHERE created_by = :migration_id ORDER BY index_name;"
        ),
        {"migration_id": MIGRATION_ID},
    ).fetchall()
    for row in rows:
        bind.execute(sa.text(f"DROP INDEX IF EXISTS public.{row[0]};"))

    bind.execute(sa.text(f"DROP TABLE IF EXISTS public.{CREATED_INDEX_TABLE};"))
    bind.execute(sa.text(f"DROP TABLE IF EXISTS public.{CLASSIFICATION_TABLE};"))
