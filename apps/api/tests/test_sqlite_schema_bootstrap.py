"""SQLite must have every table the app reads, not just the modelled ones.

``Base.metadata.create_all`` makes every table a SQLAlchemy model declares.
It cannot make the tables that exist only in the Alembic chain --
``consent_records``, ``scheduled_jobs``, ``recommendations`` and a dozen
others that migration ``0002_microservice_tables`` and
``0046_totp_mfa_and_scim_tokens`` create from raw SQL.

On PostgreSQL the chain runs, so those tables exist. On SQLite the chain is
skipped (it is PostgreSQL-only), so they do not, and the app answered 500 on
every endpoint that touches one -- ``/api/v1/consent/me`` being the first a
user meets, because Workspace Settings loads it.

The drift guard at the bottom is the important one: it compares the app's
bootstrap list against the Alembic chain and fails when a new migration adds
a table the bootstrap does not know about. Without it the next
``op.create_table`` silently reintroduces this defect.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from api.database import Base
from api.sqlite_schema import SQLITE_ONLY_TABLE_DDL, ensure_sqlite_tables

_API_ROOT = Path(__file__).resolve().parents[1]
_ALEMBIC_VERSIONS = _API_ROOT / "alembic" / "versions"


def _bootstrap_table_names() -> set[str]:
    names = set()
    for statement in SQLITE_ONLY_TABLE_DDL:
        match = re.search(
            r"CREATE TABLE IF NOT EXISTS\s+([a-z_][a-z0-9_]*)", statement, re.IGNORECASE
        )
        assert match, f"could not parse a table name out of: {statement[:80]!r}"
        names.add(match.group(1).lower())
    return names


def _alembic_created_tables() -> set[str]:
    """Every table an Alembic migration in the chain creates."""
    names: set[str] = set()
    for path in sorted(_ALEMBIC_VERSIONS.glob("*.py")):
        text_ = path.read_text(encoding="utf-8", errors="replace")
        names.update(
            m.lower()
            for m in re.findall(r'op\.create_table\(\s*["\']([^"\']+)["\']', text_)
        )
        names.update(
            m.lower()
            for m in re.findall(r'sa\.Table\(\s*["\']([^"\']+)["\']', text_)
        )
    return names


def _modelled_tables() -> set[str]:
    from api import models  # noqa: F401  (registers every model on Base)

    return {name.lower() for name in Base.metadata.tables}


async def test_bootstrap_creates_every_listed_table(tmp_path):
    db_path = tmp_path / "bootstrap.db"
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    try:
        await ensure_sqlite_tables(eng)
        async with eng.connect() as conn:
            rows = await conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            )
            present = {r[0].lower() for r in rows}
    finally:
        await eng.dispose()

    expected = _bootstrap_table_names()
    assert expected, "the bootstrap list is empty"
    missing = expected - present
    assert not missing, f"tables the bootstrap claimed but did not create: {sorted(missing)}"


async def test_bootstrap_is_idempotent(tmp_path):
    """The boot path runs on every start; a second run must not fail."""
    db_path = tmp_path / "idempotent.db"
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    try:
        await ensure_sqlite_tables(eng)
        await ensure_sqlite_tables(eng)
        async with eng.connect() as conn:
            rows = await conn.execute(
                text("SELECT COUNT(*) FROM consent_records")
            )
            assert rows.scalar() == 0
    finally:
        await eng.dispose()


async def test_consent_records_is_readable_after_bootstrap(tmp_path):
    """The exact query `/api/v1/consent/me` runs."""
    db_path = tmp_path / "consent.db"
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    try:
        await ensure_sqlite_tables(eng)
        async with eng.connect() as conn:
            rows = await conn.execute(
                text(
                    "SELECT id, user_id, tenant_id, scope, granted_at, revoked_at, "
                    "ip_address FROM consent_records WHERE user_id = :u "
                    "ORDER BY granted_at DESC"
                ),
                {"u": "a-user-id"},
            )
            assert rows.all() == []
    finally:
        await eng.dispose()


def test_bootstrap_covers_every_unmodelled_alembic_table():
    """Drift guard.

    Every table the Alembic chain creates that no SQLAlchemy model owns must
    be in the SQLite bootstrap. A migration that adds one and does not update
    this list fails here instead of 500-ing at runtime.
    """
    unmodelled = _alembic_created_tables() - _modelled_tables()
    # `alembic_version` is Alembic's own bookkeeping table, not app data.
    unmodelled.discard("alembic_version")

    bootstrap = _bootstrap_table_names()
    missing = unmodelled - bootstrap
    assert not missing, (
        "tables the Alembic chain creates that no model owns and the SQLite "
        f"bootstrap does not create: {sorted(missing)}"
    )
