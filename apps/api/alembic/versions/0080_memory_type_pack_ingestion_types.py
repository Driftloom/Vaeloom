"""Extend the career domain pack with the ingestion and entity-kinds types (0080).

Revision ID: 0080
Revises: 0079
Create Date: 2026-12-08

Why this exists
---------------
0079 made the nine profile sub-domain types first-class members of the
``career`` pack. The product decision behind it (D1, 2026-12-07) was that the
vocabulary the system already writes is the vocabulary the registry must
declare -- otherwise the registry's guarantee is false for every type it does
not know.

The scan that found those nine matched the *callee name* ``Memory``. That
match is blind to a constructor reached through an aliased import, and three
production modules import the model under a local name:

    api/ingestion/pipeline.py   ``from api.models.schema import Memory as MemoryRow``
    api/temporal/activities.py  ``from ..models.schema import Memory as _Memory``
    api/orchestrator/loop.py    ``from ..models.schema import Memory as _MemModel``

Two of the three build rows. Both bypassed the registry, and both wrote types
no pack declares:

    document_chunk   the ingestion pipeline's per-chunk rows
    tool, language   entity kinds the knowledge graph contributes that are not
                     already pack members (the Temporal activity's own
                     allow-list names ten kinds, of which these two were the
                     only undeclared ones)

So the finding was larger than it looked: not twenty-three writers but
twenty-five, and not nine undeclared types but twelve.

This revision makes those three types members, exactly as 0079 did for its
nine. The alternative -- mapping them onto an existing member -- would change
what is stored, and the whole point of the registry is to describe what the
system *does* store rather than to reshape it behind a validation layer.

What this revision does
-----------------------
The same shape as 0079: extend the ``career`` pack row's ``types`` array,
preserving the order of the types already there and anything an operator has
added by hand, and raise the row's ``version`` from 2 to 3.

``type_pack_version`` is stamped on every row, so the bump is what makes a
row written under revision 2 distinguishable from one written under revision 3.

What this revision does not do
------------------------------
It does not backfill ``memories.type_pack_version`` to 3 for existing rows.
Those rows were written under revision 2, and saying otherwise would be a
false provenance claim -- the exact kind of guess AGENTS.md forbids for the
memory subsystem. It does not re-add a CHECK constraint: the registry is the
authority, and a second one that disagrees with it is the defect 0068 removed.

Idempotence
-----------
Re-running this revision is a no-op. The merge only adds types the pack does
not already declare, and the version is only raised when the vocabulary
actually changed -- so a second run leaves the row byte-identical instead of
bumping the version again and claiming a revision that does not exist.

``downgrade()`` removes the three types and restores version 2. It does not
delete rows: a row whose type is no longer in the pack is left in place, and
the operator decides. Silently deleting a user's data to satisfy a rollback
would be a worse outcome than a row the registry no longer vouches for.
"""

import json
import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0080"
down_revision: str | None = "0079"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "memory_type_packs"
_SLUG = "career"

#: Tables excluded from the coverage guard. Carried forward unchanged from 0079
#: (which carries it from 0078, 0069, 0068, 0067 and 0066): ``alembic_version``
#: is the migrator's own bookkeeping and is not part of the application schema.
EXEMPT_TABLES = frozenset({"alembic_version"})

# The three types this revision adds, in the order they are appended.
#
# Parsed out of this file by ``tests/test_memory_type_packs.py`` and
# concatenated onto the literals of migrations 0068 and 0079 to reconstruct the
# pack the chain produces -- the same drift-guard shape those revisions use,
# extended across the three that now own the vocabulary between them.
_ADDED_TYPES: tuple[str, ...] = (
    # The ingestion pipeline's per-chunk rows.
    "document_chunk",
    # The entity kinds the knowledge graph contributes that are not already
    # pack members.
    "tool", "language",
)

# The revision the pack carries once the three types are in it.
_PACK_VERSION = 3

logger = logging.getLogger("alembic.runtime.migration")


def _safe(conn, sql: str) -> None:
    """Run ``sql`` under a savepoint, re-raising on failure.

    The same shape as ``0079_memory_type_pack_profile_types._safe``, with the
    savepoint retargeted to this revision: a partially applied rerun must not
    leave the pack half-extended, and a skipped statement here would read to the
    application as a successful migration that left the registry claiming a
    vocabulary the rows are not validated against.
    """
    is_pg = op.get_context().dialect.name == "postgresql"
    if not is_pg:
        return
    conn.execute(sa.text("SAVEPOINT sp_0080"))
    try:
        conn.execute(sa.text(sql))
        conn.execute(sa.text("RELEASE SAVEPOINT sp_0080"))
    except Exception:
        conn.execute(sa.text("ROLLBACK TO SAVEPOINT sp_0080"))
        raise


def _merge(current: list[str]) -> list[str]:
    """``current`` plus the added types, in order, without duplicates.

    Append-only and order-preserving on purpose: the existing types keep their
    positions, so a type's index in the pack is stable across this revision.
    Anything an operator added by hand stays where it was.
    """
    merged = list(current)
    for value in _ADDED_TYPES:
        if value not in merged:
            merged.append(value)
    return merged


def _assert_chain_coverage(bind) -> None:
    """Re-run the end-state RLS coverage guard, because 0079 is no longer terminal.

    Carried forward unchanged from 0079, which carries it from 0078, 0069, 0068,
    0067 and 0066. Each appended revision moves the guard one step earlier in
    the chain, where it can no longer observe the newest change.

    The wording is the chain's established sentinel ("Migration chain finished
    with incomplete RLS coverage") because
    ``tests/test_migration_chain_pg.py::test_head_includes_the_rls_coverage_guard``
    asserts that the head migration carries it. A differently-worded guard would
    be a guard the chain's own test cannot see.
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
            "0080 found no tables in the public schema. Either the chain did "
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
        # The pack table's contents are data, not DDL, but this revision is
        # written against the JSONB column 0068 created. SQLite test runs
        # create the table from Base.metadata and seed it from the same
        # constant (apps/api/tests/conftest.py), so there is nothing to do here.
        return

    run = lambda s: _safe(bind, s)  # noqa: E731

    row = bind.execute(
        sa.text(f"SELECT version, types FROM {_TABLE} WHERE slug = :slug"),
        {"slug": _SLUG},
    ).mappings().first()
    if row is None:
        raise RuntimeError(
            f"0080 found no {_SLUG!r} row in {_TABLE}. The 0068 seed is missing, "
            "so there is no pack to extend. Refusing to pass."
        )

    current = list(row["types"] or [])
    merged = _merge(current)
    if merged == current:
        # Already extended. The version is left alone rather than raised again:
        # a second run must not claim a revision that does not exist.
        logger.info(
            "0080: the %r pack already declares every added type; leaving version %s alone",
            _SLUG,
            row["version"],
        )
    else:
        payload = json.dumps(merged).replace("'", "''")
        # GREATEST, not a plain assignment: the revision is raised to 3 but never
        # lowered. An operator who has already labelled the row with a higher
        # revision has described *their* vocabulary, and this revision extends
        # that vocabulary rather than replacing it -- dropping their number would
        # silently re-attribute every row written under it.
        run(
            f"""
            UPDATE {_TABLE}
            SET types = '{payload}'::jsonb,
                version = GREATEST(version, {_PACK_VERSION})
            WHERE slug = '{_SLUG}';
            """
        )
        logger.info(
            "0080: extended the %r pack from %d to %d type(s) (version %s -> %s)",
            _SLUG,
            len(current),
            len(merged),
            row["version"],
            _PACK_VERSION,
        )

    _assert_chain_coverage(bind)


def downgrade() -> None:
    """Remove the three added types and restore version 2.

    Rows are left alone. A row whose type is no longer in the pack is not
    deleted -- the operator decides what happens to it. Deleting a user's data
    to satisfy a rollback would trade a recoverable schema mismatch for
    unrecoverable data loss.
    """
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    run = lambda s: _safe(bind, s)  # noqa: E731

    row = bind.execute(
        sa.text(f"SELECT version, types FROM {_TABLE} WHERE slug = :slug"),
        {"slug": _SLUG},
    ).mappings().first()
    if row is None:
        return

    current = list(row["types"] or [])
    trimmed = [value for value in current if value not in _ADDED_TYPES]
    if trimmed == current:
        return

    payload = json.dumps(trimmed).replace("'", "''")
    run(
        f"""
        UPDATE {_TABLE}
        SET types = '{payload}'::jsonb, version = 2
        WHERE slug = '{_SLUG}';
        """
    )
    logger.info(
        "0080 downgrade: the %r pack is back to %d type(s) (version 2)",
        _SLUG,
        len(trimmed),
    )
