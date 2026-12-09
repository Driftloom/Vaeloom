"""
Backfill embeddings for memory rows written before the builder embedded.

Rows created by writers that never embedded carry ``embedding IS NULL``:
vector search cannot see them (the cosine fallback only runs when the
primary vector store returns nothing, and those rows are not in it), so
they surface only through keyword search. This script embeds them through
the same best-effort path new writes use
(``memory_service._best_effort_embedding`` -- EEO carve-out included),
persists the column, and upserts the vector-store record primary search
actually reads, mirroring the parity upsert in ``build_memory``.

Usage (from the repository root):

    uv run --project apps/api python apps/api/scripts/backfill_memory_embeddings.py --dry-run
    uv run --project apps/api python apps/api/scripts/backfill_memory_embeddings.py [--limit N]

Writes are refused against a non-local database unless
``ALLOW_REMOTE_BACKFILL=1`` is set in the *deploy* environment (never on a
workstation -- see the remote-DDL guard in AGENTS.md). ``--dry-run`` only
counts and never writes, locally or remotely.
"""

import argparse
import asyncio
import logging
import os

from sqlalchemy import or_, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

logger = logging.getLogger(__name__)


def _is_local_database(url: str) -> bool:
    """SQLite and loopback targets only (mirrors seed.py's local guard)."""
    if url.startswith("sqlite"):
        return True
    host = (make_url(url).host or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"} or host.startswith("/")


async def backfill_memory_embeddings(
    db: AsyncSession,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    batch_size: int = 100,
) -> dict[str, int]:
    """Embed every vectorless, non-superseded memory row reachable via ``db``.

    Returns exact counts: scanned / updated / skipped (provider returned
    no vector). Idempotent: rows with an embedding are never re-scanned.
    """
    from api.models.schema import Memory
    from api.services.memory_service import _best_effort_embedding

    stmt = (
        select(Memory)
        .where(
            Memory.embedding.is_(None),
            or_(Memory.status.is_(None), Memory.status != "superseded"),
        )
        .order_by(Memory.created_at)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = (await db.execute(stmt)).scalars().all()

    updated = 0
    skipped = 0
    for row in rows:
        if dry_run:
            continue
        embedding = await _best_effort_embedding(
            db,
            row.type,
            {"content": row.content, "title": row.title, "summary": row.summary},
            row.user_id,
            row.workspace_id,
        )
        if embedding is None:
            skipped += 1
            continue
        row.embedding = embedding
        # Parity with build_memory: publish to the index primary search
        # reads. Best-effort inside the helper -- a vector store outage
        # must not fail the backfill of the column.
        from api.services.memory_service import publish_memory_vector

        await publish_memory_vector(db, row)
        updated += 1
        if updated % batch_size == 0:
            await db.commit()
    if not dry_run:
        await db.commit()
    return {"scanned": len(rows), "updated": updated, "skipped": skipped}


async def _main_async(dry_run: bool, limit: int | None) -> None:
    db_url = (
        os.environ.get("DATABASE__URL")
        or os.environ.get("DATABASE_URL")
        or "sqlite+aiosqlite:///./dev.db"
    )
    if not dry_run and not _is_local_database(db_url):
        if os.environ.get("ALLOW_REMOTE_BACKFILL", "").lower() not in ("1", "true", "yes"):
            raise SystemExit(
                "REFUSED: backfill writes embeddings against a non-local database. "
                "Point DATABASE__URL at SQLite/localhost, run with --dry-run, or set "
                "ALLOW_REMOTE_BACKFILL=1 in the deploy environment only."
            )

    is_sqlite = db_url.startswith("sqlite")
    if is_sqlite:
        # Model columns capture PostgreSQL dialect types at class-definition
        # time; install the SQLite shims before importing them (see seed.py).
        from api.sqlite_compat import install_sqlite_type_shims

        install_sqlite_type_shims()

    engine = create_async_engine(db_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with async_session() as db:
            stats = await backfill_memory_embeddings(db, dry_run=dry_run, limit=limit)
    finally:
        await engine.dispose()
    verb = "would update" if dry_run else "updated"
    print(
        f"scanned={stats['scanned']} {verb}={stats['updated']} "
        f"skipped_no_vector={stats['skipped']}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="count only; write nothing")
    parser.add_argument("--limit", type=int, default=None, help="max rows to scan")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(_main_async(dry_run=args.dry_run, limit=args.limit))


if __name__ == "__main__":
    main()
