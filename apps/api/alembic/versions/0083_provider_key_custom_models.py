"""Add optional base_url and custom_models columns to provider_keys (0083).

Revision ID: 0083
Revises: 0082
Create Date: 2027-01-02

Allows BYOK credentials for ``openrouter``, ``ollama``, and OpenAI-compatible
``custom`` endpoints (e.g. Astra or self-hosted gateways) to declare an
SSRF-validated base URL and user-configured model IDs without editing code.

Both columns are nullable and additive, leaving existing rows and the table's
existing FORCE RLS policies unchanged. Re-runs ``_assert_chain_coverage`` at
the new chain head so schema-wide RLS guarantees stay enforced.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0083"
down_revision: Union[str, None] = "0082"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EXEMPT_TABLES = frozenset({"alembic_version"})


def _column_exists(bind, table_name: str, column_name: str) -> bool:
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
    """Re-run the schema-wide FORCE RLS coverage guard at the terminal revision."""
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
            "0083 found no tables in the public schema. Either the chain did "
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
    if not _column_exists(bind, "provider_keys", "base_url"):
        op.add_column(
            "provider_keys",
            sa.Column("base_url", sa.String(length=500), nullable=True),
        )
    if not _column_exists(bind, "provider_keys", "custom_models"):
        op.add_column(
            "provider_keys",
            sa.Column("custom_models", sa.JSON(), nullable=True),
        )
    _assert_chain_coverage(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if _column_exists(bind, "provider_keys", "custom_models"):
        op.drop_column("provider_keys", "custom_models")
    if _column_exists(bind, "provider_keys", "base_url"):
        op.drop_column("provider_keys", "base_url")
