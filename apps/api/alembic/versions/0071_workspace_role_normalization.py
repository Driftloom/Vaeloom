"""Normalise stored workspace roles to the lowercase enum (A8 / D-061).

Authorization compares case-insensitively through ``api.roles.normalize_role``,
but the database should hold one spelling so SQL predicates and operators can
rely on it. Legacy rows were written as ``ADMIN`` by tenant provisioning and as
lowercase by workspace invitations; this migration collapses both to lowercase.

Unknown values are lowercased but not coerced: they rank 0 at authorization
time, so inventing a role cannot gain privilege. A downgrade cannot reconstruct
the original mixed casing (``ADMIN`` and ``admin`` are indistinguishable after
normalisation), so it is deliberately a no-op rather than a false reversal.

Revision ID: 0071
Revises: 0070
Create Date: 2026-12-05
"""

from typing import Union

from alembic import op

revision: str = "0071"
down_revision: Union[str, None] = "0070"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE workspace_users
        SET role = lower(role)
        WHERE role IS NOT NULL
          AND role <> lower(role)
        """
    )


def downgrade() -> None:
    # The original casing carried no semantics and cannot be recovered per row.
    pass
