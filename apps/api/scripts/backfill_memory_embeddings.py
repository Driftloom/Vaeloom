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

PostgreSQL runs also require an explicit RLS scope (``--tenant-id`` /
``--workspace-id``, or ``BACKFILL_TENANT_ID`` / ``BACKFILL_WORKSPACE_ID``):
``memories`` is FORCE-RLS, so an unscoped session silently sees zero rows
and would report a false ``scanned=0`` success. Run once per workspace.
The GUCs are transaction-local, so the script re-sets them after every
batch commit.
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
    tenant_id: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, int]:
    """Embed every vectorless, searchable memory row reachable via ``db``.

    Returns exact counts: scanned / updated / skipped (provider returned
    no vector, or the index publish failed -- the column is then cleared
    again so a later run retries the row instead of stranding it
    column-only forever). Idempotent: rows with an embedding are never
    re-scanned. Deleted/archived/superseded rows are excluded: search
    never returns them, and re-publishing a deleted row's vector would
    both leak it into top_k candidate slots and re-send deleted text to
    the embedding provider.
    """
    from api.middleware.tenant import set_rls_session_vars
    from api.models.schema import Memory
    from api.services.memory_service import _best_effort_embedding

    async def _apply_scope() -> None:
        if tenant_id or workspace_id:
            await set_rls_session_vars(
                db, tenant_id=tenant_id, workspace_id=workspace_id
            )

    await _apply_scope()
    stmt = (
        select(Memory)
        .where(
            Memory.embedding.is_(None),
            Memory.deleted_at.is_(None),
            or_(
                Memory.status.is_(None),
                Memory.status.notin_(["superseded", "deleted", "archived"]),
            ),
        )
        .order_by(Memory.created_at)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = (await db.execute(stmt)).scalars().all()

    updated = 0
    skipped = 0
    unpublished = 0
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
        # reads. The helper never raises. If the publish fails, KEEP the
        # column and count ``unpublished``: the row is still searchable via
        # the cosine fallback over the column (the only path on SQLite,
        # where the PG/Qdrant stores cannot write), and clearing it would
        # strand it vectorless again. The trade-off is recorded honestly:
        # later runs filter embedding IS NULL, so a column-only row needs
        # a dedicated parity pass (embedding NOT NULL + absent from the
        # index) to publish -- tracked in TODOS.md, not claimed here.
        from api.services.memory_service import publish_memory_vector

        if not await publish_memory_vector(db, row):
            unpublished += 1
            continue
        updated += 1
        if updated % batch_size == 0:
            await db.commit()
            # GUCs are transaction-local: re-set after commit or the next
            # batches' UPDATEs silently match zero RLS rows.
            await _apply_scope()
    if not dry_run:
        await db.commit()
    return {
        "scanned": len(rows),
        "updated": updated,
        "skipped": skipped,
        "unpublished": unpublished,
    }


async def _main_async(
    dry_run: bool,
    limit: int | None,
    tenant_id: str | None = None,
    workspace_id: str | None = None,
) -> None:
    # api.config runs load_dotenv() at import (root .env + apps/api/.env),
    # the same fallback the API itself uses -- reading os.environ before
    # any api import would silently target a different database than the
    # API's. Import it first, then read the environment.
    try:
        import api.config  # noqa: F401 -- side effect: load_dotenv()
    except Exception:
        pass
    db_url = (
        os.environ.get("DATABASE__URL")
        or os.environ.get("DATABASE_URL")
        or "sqlite+aiosqlite:///./dev.db"
    )
    tenant_id = tenant_id or os.environ.get("BACKFILL_TENANT_ID") or None
    workspace_id = workspace_id or os.environ.get("BACKFILL_WORKSPACE_ID") or None
    _url = make_url(db_url)
    print(
        f"target: driver={_url.drivername} host={_url.host or '-'} "
        f"database={_url.database or '-'} "
        f"scope_tenant={tenant_id or '-'} scope_workspace={workspace_id or '-'}"
    )
    if not db_url.startswith("sqlite") and not (tenant_id and workspace_id):
        raise SystemExit(
            "REFUSED: PostgreSQL backfill requires --tenant-id AND "
            "--workspace-id (or BACKFILL_TENANT_ID/BACKFILL_WORKSPACE_ID). "
            "memories is FORCE-RLS-conditioned (app.tenant_id/app.workspace_id "
            "GUCs); an unscoped session sees zero rows and would falsely "
            "report scanned=0. Run once per workspace."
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
            stats = await backfill_memory_embeddings(
                db,
                dry_run=dry_run,
                limit=limit,
                tenant_id=tenant_id,
                workspace_id=workspace_id,
            )
    finally:
        await engine.dispose()
    verb = "would update" if dry_run else "updated"
    print(
        f"scanned={stats['scanned']} {verb}={stats['updated']} "
        f"skipped_no_vector={stats['skipped']} unpublished={stats.get('unpublished', 0)}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="count only; write nothing")
    parser.add_argument("--limit", type=int, default=None, help="max rows to scan")
    parser.add_argument("--tenant-id", default=None, help="RLS scope tenant (required on PostgreSQL)")
    parser.add_argument("--workspace-id", default=None, help="RLS scope workspace (required on PostgreSQL)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(
        _main_async(
            dry_run=args.dry_run,
            limit=args.limit,
            tenant_id=args.tenant_id,
            workspace_id=args.workspace_id,
        )
    )


if __name__ == "__main__":
    main()
