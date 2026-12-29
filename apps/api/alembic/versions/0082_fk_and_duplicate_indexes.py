"""Add covering FK indexes and drop duplicate loop_checkpoints index (0082).

Revision ID: 0082
Revises: 0081
Create Date: 2026-12-29

Why this exists
---------------
Supabase Performance Advisor reported:

1. ``0009_duplicate_index``: ``public.loop_checkpoints`` has two identical
   indexes on ``workspace_id`` (``idx_loop_checkpoints_workspace_id`` and
   ``ix_loop_checkpoints_workspace_id``). The latter was created by SQLAlchemy
   ``index=True`` on ``LoopCheckpoint.workspace_id``, which is removed in the
   same change so ``Base.metadata.create_all`` stops recreating it.
2. ``0001_unindexed_foreign_keys``: 19 foreign key constraints in ``public``
   had no covering B-tree index, forcing sequential scans on JOINs and
   ``ON DELETE CASCADE`` operations.

All statements are idempotent (``IF NOT EXISTS`` / ``IF EXISTS``) and
reversible on downgrade.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0082"
down_revision: Union[str, None] = "0081"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: (index_name, table_name, column_name)
#: Reuses existing ORM __table_args__ index names where declared.
FK_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("idx_agent_actions_approval_request_id", "agent_actions", "approval_request_id"),
    ("idx_agent_executions_agent_id", "agent_executions", "agent_id"),
    ("idx_agent_schedules_agent_id", "agent_schedules", "agent_id"),
    ("idx_approval_decision_approval_request_id", "approval_decision", "approval_request_id"),
    ("idx_approval_decision_decided_by", "approval_decision", "decided_by"),
    ("idx_document_shares_source_workspace_id", "document_shares", "source_workspace_id"),
    ("idx_documents_source_connector_id", "documents", "source_connector_id"),
    ("idx_folders_parent_id", "folders", "parent_id"),
    ("idx_job_executions_job_id", "job_executions", "job_id"),
    ("idx_marketplace_listings_plugin_id", "marketplace_listings", "plugin_id"),
    ("idx_memories_supersedes_id", "memories", "supersedes_id"),
    ("idx_memory_records_supersedes_id", "memory_records", "supersedes_id"),
    ("idx_organization_invitations_invited_by", "organization_invitations", "invited_by"),
    ("idx_plugin_executions_plugin_id", "plugin_executions", "plugin_id"),
    ("idx_relationships_from_entity", "relationships", "from_entity_id"),
    ("idx_relationships_to_entity", "relationships", "to_entity_id"),
    ("idx_webhook_deliveries_webhook_id", "webhook_deliveries", "webhook_id"),
    ("idx_workspace_invitations_invited_by", "workspace_invitations", "invited_by"),
    ("idx_workspace_plugin_installs_installed_by", "workspace_plugin_installs", "installed_by"),
)


#: Indexes from ``FK_INDEXES`` that already existed in earlier migrations
#: (0015/0058). ``upgrade()`` leaves them untouched via ``IF NOT EXISTS``, and
#: ``downgrade()`` must not delete them.
HISTORICAL_INDEXES: frozenset[str] = frozenset({"idx_webhook_deliveries_webhook_id"})

#: Tables excluded from the schema-wide RLS coverage guard (carried forward
#: from 0066..0080).
EXEMPT_TABLES = frozenset({"alembic_version"})


def _table_and_column_exist(bind, table_name: str, column_name: str) -> bool:
    return bool(
        bind.execute(
            sa.text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "AND table_name = :t AND column_name = :c"
            ),
            {"t": table_name, "c": column_name},
        ).scalar()
    )


def _assert_chain_coverage(bind) -> None:
    """Re-run the end-state RLS coverage guard at the new migration head.

    Carried forward from 0080 (and 0079..0066) so
    ``tests/test_migration_chain_pg.py::test_head_includes_the_rls_coverage_guard``
    continues to verify that the terminal revision checks every public table.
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
            "0082 found no tables in the public schema. Either the chain did "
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

    # Drop duplicate index created by ORM index=True on LoopCheckpoint.workspace_id
    # (idx_loop_checkpoints_workspace_id remains).
    bind.execute(sa.text("DROP INDEX IF EXISTS public.ix_loop_checkpoints_workspace_id"))

    for idx_name, table_name, column_name in FK_INDEXES:
        if not _table_and_column_exist(bind, table_name, column_name):
            continue
        bind.execute(
            sa.text(
                f"CREATE INDEX IF NOT EXISTS {idx_name} "
                f"ON public.{table_name} ({column_name})"
            )
        )

    _assert_chain_coverage(bind)


def downgrade() -> None:
    bind = op.get_bind()

    for idx_name, _table_name, _column_name in reversed(FK_INDEXES):
        if idx_name in HISTORICAL_INDEXES:
            continue
        bind.execute(sa.text(f"DROP INDEX IF EXISTS public.{idx_name}"))

    if _table_and_column_exist(bind, "loop_checkpoints", "workspace_id"):
        bind.execute(
            sa.text(
                "CREATE INDEX IF NOT EXISTS ix_loop_checkpoints_workspace_id "
                "ON public.loop_checkpoints (workspace_id)"
            )
        )
