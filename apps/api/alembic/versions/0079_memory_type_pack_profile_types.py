"""Extend the built-in career domain pack with the profile sub-domains (0079).

Revision ID: 0079
Revises: 0078
Create Date: 2026-12-07

Why this exists
---------------
0068 moved the memory taxonomy out of a CHECK constraint and into
``memory_type_packs``, and seeded the ``career`` pack with the 24 types that
constraint used to enforce. It also dropped ``ck_memories_type_valid``, which
made the registry the *only* thing between a caller and an unvalidated
``memories.type``.

The registry was then declared to be the guard, but production code had been
writing types no pack declared for months. The duplicate-code audit (2026-12-06,
finding P0-1) measured twenty-two production writers that built ``Memory(...)``
directly -- eighteen of them in ``profile_service.py`` -- and every one of them
bypassed the registry. The types they wrote were real, in-use vocabulary:

    profile sub-domains   education, skill_profile, career_history, social_links
    vault & directives    eeo_vault, agent_directives, company_blacklist,
                          screening_questions
    the memory agent      person

Nine types that no pack declared. The registry's guarantee was therefore false
for every one of them, and a guard that rejects types the system is actively
using is not a guard -- it is a landmine, and the only reason it had not fired
was that the writes never went through it.

This revision makes those nine types first-class members of the ``career`` pack,
so the vocabulary the system already uses is the vocabulary the registry
declares. The product decision (D1, 2026-12-07) was to *extend* the pack rather
than to rewrite the writers to use only the 24: the types describe real
sub-domains of the career domain, and a taxonomy that cannot express a
sub-domain of itself is the wrong shape.

What this revision does
-----------------------
One thing: it extends the ``career`` pack row's ``types`` array and bumps its
``version`` from 1 to 2.

* **Append, not rewrite.** The nine types are appended to whatever the pack
  already declares, and any type an operator has added by hand is preserved.
  A migration that overwrites the row would delete an operator's vocabulary
  with no record of it -- the same data loss 0068's ``ON CONFLICT DO NOTHING``
  was written to avoid.
* **Order is preserved.** The existing 24 keep their positions and the nine
  arrive after them, so ``services.memory_type_packs.CAREER_TYPES`` stays
  exactly ``0068's literal + this file's literal``. That is the shape the
  drift guard in ``tests/test_memory_type_packs.py`` asserts, and it is why
  this file declares only the *added* types rather than a second copy of all
  33.
* **The version is bumped.** ``type_pack_version`` is stamped on every row, so
  it is the answer to "which revision of which pack legalised this row". Rows
  written before this revision keep the version 1 they were written under;
  rows written after it carry 2. The bump is what makes the two distinguishable.
  The bump is ``GREATEST(version, 2)``, so it raises a stale revision but never
  lowers an operator's higher one.

What this revision does not do
------------------------------
It does not backfill ``memories.type_pack_version`` to 2 for existing rows.
Those rows were written under revision 1, and saying otherwise would be a
false provenance claim -- the exact kind of guess AGENTS.md forbids for the
memory subsystem. It does not re-add a CHECK constraint: the registry is the
authority, and a second one that disagrees with it is the defect 0068 removed.

Idempotence
-----------
Re-running this revision is a no-op. The merge only adds types the pack does
not already declare, and the version is only raised when the vocabulary
actually changed -- so a second run leaves the row byte-identical instead of
bumping the version again and claiming a revision that does not exist.

``downgrade()`` removes the nine types and restores version 1. It does not
delete rows: a row whose type is no longer in the pack is left in place, and
the operator decides. Silently deleting a user's career history to satisfy a
rollback would be a worse outcome than a row the registry no longer vouches
for.
"""

import json
import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0079"
down_revision: str | None = "0078"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "memory_type_packs"
_SLUG = "career"

#: Tables excluded from the coverage guard. Carried forward unchanged from 0078
#: (which carries it from 0069, 0068, 0067 and 0066): ``alembic_version`` is
#: the migrator's own bookkeeping and is not part of the application schema.
EXEMPT_TABLES = frozenset({"alembic_version"})

# The nine types this revision adds, in the order they are appended.
#
# Parsed out of this file by ``tests/test_memory_type_packs.py`` and concatenated
# onto migration 0068's literal to reconstruct the pack the chain produces --
# which is the same drift-guard shape 0068's own test uses, extended across the
# two revisions that now own the vocabulary between them.
_ADDED_TYPES: tuple[str, ...] = (
    # The profile sub-domains.
    "education", "skill_profile", "career_history", "social_links",
    # The vault, agent-directive and screening records.
    "eeo_vault", "agent_directives", "company_blacklist", "screening_questions",
    # The memory agent's own entity type.
    "person",
)

# The revision the pack carries once the nine types are in it.
_PACK_VERSION = 2

logger = logging.getLogger("alembic.runtime.migration")


def _safe(conn, sql: str) -> None:
    """Run ``sql`` under a savepoint, re-raising on failure.

    The same shape as ``0068_memory_type_packs._safe``, with the savepoint
    retargeted to this revision: a partially applied rerun must not leave the
    pack half-extended, and a skipped statement here would read to the
    application as a successful migration that left the registry claiming a
    vocabulary the rows are not validated against.
    """
    is_pg = op.get_context().dialect.name == "postgresql"
    if not is_pg:
        return
    conn.execute(sa.text("SAVEPOINT sp_0079"))
    try:
        conn.execute(sa.text(sql))
        conn.execute(sa.text("RELEASE SAVEPOINT sp_0079"))
    except Exception:
        conn.execute(sa.text("ROLLBACK TO SAVEPOINT sp_0079"))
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
    """Re-run the end-state RLS coverage guard, because 0078 is no longer terminal.

    Carried forward unchanged from 0078, which carries it from 0069, 0068,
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
            "0079 found no tables in the public schema. Either the chain did "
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
            f"0079 found no {_SLUG!r} row in {_TABLE}. The 0068 seed is missing, "
            "so there is no pack to extend. Refusing to pass."
        )

    current = list(row["types"] or [])
    merged = _merge(current)
    if merged == current:
        # Already extended. The version is left alone rather than raised again:
        # a second run must not claim a revision that does not exist.
        logger.info(
            "0079: the %r pack already declares every added type; leaving version %s alone",
            _SLUG,
            row["version"],
        )
    else:
        payload = json.dumps(merged).replace("'", "''")
        # GREATEST, not a plain assignment: the revision is raised to 2 but never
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
            "0079: extended the %r pack from %d to %d type(s) (version %s -> %s)",
            _SLUG,
            len(current),
            len(merged),
            row["version"],
            _PACK_VERSION,
        )

    _assert_chain_coverage(bind)


def downgrade() -> None:
    """Remove the nine added types and restore version 1.

    Rows are left alone. A row whose type is no longer in the pack is not
    deleted -- the operator decides what happens to it. Deleting a user's
    career history to satisfy a rollback would trade a recoverable schema
    mismatch for unrecoverable data loss.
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
        SET types = '{payload}'::jsonb, version = 1
        WHERE slug = '{_SLUG}';
        """
    )
    logger.info(
        "0079 downgrade: the %r pack is back to %d type(s) (version 1)",
        _SLUG,
        len(trimmed),
    )
