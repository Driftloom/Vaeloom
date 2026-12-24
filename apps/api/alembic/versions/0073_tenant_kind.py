"""Tenant classification column (A1).

Revision ID: 0073
Revises: 0072
Create Date: 2026-12-05

Why this exists
---------------
A1 gives every new signup a distinct personal tenant. The provisioning report
and the operator-run backfill need to tell a signup-provisioned tenant apart
from an organization tenant without inferring it from the slug or from the
absence of users.

The column is additive and nullable-free with a server default, so every
existing tenant (the shared ``default`` tenant included) becomes
``organization`` without a backfill update.

No RLS change: ``tenants`` already carries forced RLS and a scoped policy.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0073"
down_revision: Union[str, None] = "0072"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MIGRATION_ID = "0073"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {col["name"] for col in inspector.get_columns("tenants")}
    if "kind" in columns:
        return
    op.add_column(
        "tenants",
        sa.Column("kind", sa.String(length=20), nullable=False, server_default="organization"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {col["name"] for col in inspector.get_columns("tenants")}
    if "kind" not in columns:
        return
    op.drop_column("tenants", "kind")
