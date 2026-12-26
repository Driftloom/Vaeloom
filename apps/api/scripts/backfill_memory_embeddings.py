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

Credentials model and RLS scope
-------------------------------
Use the same runtime credentials the API uses: the least-privilege,
non-BYPASSRLS role in ``DATABASE__URL``. This script does **not** require (or
change the access model to) a superuser/BYPASSRLS role. PostgreSQL runs must
name the workspace and tenant explicitly (``--tenant-id`` and
``--workspace-id``, or ``BACKFILL_TENANT_ID`` / ``BACKFILL_WORKSPACE_ID``);
the script sets ``app.tenant_id`` / ``app.workspace_id`` with
``set_rls_session_vars`` so a runtime-equivalent role can read and update
``memories``, which is FORCE-RLS conditioned on both GUCs. It also keeps
explicit ``tenant_id`` / ``workspace_id`` predicates on every SELECT so an
administrative (BYPASSRLS) connection is still constrained to the requested
scope. Before processing -- and after every per-row commit, which ends the
transaction-scoped GUCs -- the script re-applies the GUCs and checks that they
match the requested scope. It also verifies the workspace belongs to the
tenant. Failure to establish the scope raises instead of printing a false
``scanned=0`` success.

Each candidate is re-read under a row lock (``SELECT ... FOR UPDATE`` on
PostgreSQL; a plain re-read on SQLite) before its text is sent to the
embedding provider, and the lock is held through publication and the row's
commit. A row deleted/archived/superseded after candidate selection is
therefore skipped before its text leaves the process. Each row commits
individually -- the lock boundary matches the commit boundary -- so a long
provider run does not hold one transaction open across the whole batch.

Publish failures leave the row retryable: if the provider returns no vector
or ``publish_memory_vector`` fails, the row's ``embedding`` stays/returns
``NULL`` and is counted separately (``skipped_no_vector`` vs
``skipped_publish_failed``). A later run selects it again.

Usage (from the repository root):

    uv run --project apps/api python apps/api/scripts/backfill_memory_embeddings.py --dry-run
    uv run --project apps/api python apps/api/scripts/backfill_memory_embeddings.py \
        --tenant-id <tenant-uuid> --workspace-id <workspace-uuid> [--limit N]

Run the ``--dry-run`` first, then the real run once per workspace. Repeat
after fixing a provider or vector-index outage; failed rows were left NULL so
they are picked up again.

Writes are refused against a non-local database unless
``ALLOW_REMOTE_BACKFILL=1`` is set in the *deploy* environment (never on a
workstation -- see the remote-DDL guard in AGENTS.md). ``--dry-run`` only
counts and never writes, locally or remotely.

The database URL is loaded the same way the API loads it (``api.config``
imports ``load_dotenv`` for root ``.env`` / ``apps/api/.env``) and normalized
with ``api.config.normalize_database_url`` (``postgresql://`` ->
``postgresql+asyncpg://``, ``sslmode=`` -> ``ssl=``) before the engine is
created. With no URL configured it falls back to
``sqlite+aiosqlite:///./dev.db``.
"""

import argparse
import asyncio
import logging
import os
import uuid

from sqlalchemy import or_, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

logger = logging.getLogger(__name__)

_INELIGIBLE_STATUSES = ("superseded", "deleted", "archived")


def _is_local_database(url: str) -> bool:
    """SQLite and loopback targets only (mirrors seed.py's local guard)."""
    if url.startswith("sqlite"):
        return True
    host = (make_url(url).host or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"} or host.startswith("/")


def _scope_uuid(value: str | None, label: str) -> uuid.UUID | None:
    """Coerce a CLI/env scope value to UUID; blank means unscoped (SQLite only)."""
    if value is None:
        return None
    text_value = str(value).strip()
    if not text_value:
        return None
    try:
        return uuid.UUID(text_value)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{label} must be a UUID, got {value!r}") from exc


def _dialect_name(db: AsyncSession) -> str:
    try:
        bind = db.get_bind()
        return str(getattr(getattr(bind, "dialect", None), "name", "") or "")
    except Exception:
        return ""


def _eligible_predicates(memory_model):
    return (
        memory_model.embedding.is_(None),
        memory_model.deleted_at.is_(None),
        or_(
            memory_model.status.is_(None),
            memory_model.status.notin_(list(_INELIGIBLE_STATUSES)),
        ),
    )


def _scope_predicates(memory_model, tenant_uuid, workspace_uuid):
    predicates = []
    if tenant_uuid is not None:
        predicates.append(memory_model.tenant_id == tenant_uuid)
    if workspace_uuid is not None:
        predicates.append(memory_model.workspace_id == workspace_uuid)
    return tuple(predicates)


async def _assert_scope_applied(
    db: AsyncSession, *, is_postgres: bool, tenant_uuid, workspace_uuid
) -> None:
    """Fail loudly when the transaction-scoped RLS GUCs did not take effect.

    ``set_rls_session_vars`` swallows errors (fail-closed zero rows) and
    transaction-local GUCs disappear at commit. Checking the effective values
    on PostgreSQL turns a would-be ``scanned=0`` false success into an error.
    A BYPASSRLS/superuser role or a table without FORCE RLS is not affected by
    the GUCs (explicit scope predicates still constrain it).
    """
    if not is_postgres:
        return
    row = (
        await db.execute(
            text(
                "SELECT "
                "COALESCE((SELECT rolbypassrls OR rolsuper FROM pg_roles "
                "WHERE rolname = current_user), false), "
                "COALESCE((SELECT relrowsecurity AND relforcerowsecurity "
                "FROM pg_class WHERE oid = to_regclass('public.memories')), false), "
                "current_setting('app.tenant_id', true), "
                "current_setting('app.workspace_id', true)"
            )
        )
    ).first()
    bypass, rls_forced, current_tenant, current_workspace = row
    if bypass or not rls_forced:
        return
    if str(current_tenant or "") != str(tenant_uuid) or str(current_workspace or "") != str(
        workspace_uuid
    ):
        raise RuntimeError(
            "RLS scope was not applied (memories is FORCE-RLS): expected "
            f"tenant={tenant_uuid} workspace={workspace_uuid}, found "
            f"app.tenant_id={current_tenant!r} app.workspace_id={current_workspace!r}. "
            "Refusing to continue because rows would be hidden."
        )


async def _assert_scope_target(
    db: AsyncSession, *, is_postgres: bool, tenant_uuid, workspace_uuid
) -> None:
    """Validate the tenant/workspace pair on PostgreSQL when the helper exists.

    ``app_tenant_for_workspace`` is a SECURITY DEFINER helper granted to the
    runtime role (migration 0036). It catches a mistyped workspace or a scope
    whose tenant does not own the workspace, which would otherwise hide every
    row and look like a successful zero-row run. If the helper is absent on an
    older database, the GUC check plus explicit predicates still apply.
    """
    if not is_postgres or workspace_uuid is None or tenant_uuid is None:
        return
    try:
        async with db.begin_nested():
            owner_tenant = (
                await db.execute(
                    text("SELECT app_tenant_for_workspace(CAST(:wid AS uuid))"),
                    {"wid": str(workspace_uuid)},
                )
            ).scalar_one_or_none()
    except Exception as exc:
        logger.warning(
            "Could not verify workspace/tenant scope via app_tenant_for_workspace (%s); "
            "continuing with GUC and explicit-predicate scope checks",
            type(exc).__name__,
        )
        return
    if owner_tenant is None:
        raise RuntimeError(
            f"workspace {workspace_uuid} was not found via app_tenant_for_workspace; "
            "refusing to report scanned=0 for an invalid scope"
        )
    if str(owner_tenant) != str(tenant_uuid):
        raise RuntimeError(
            f"scope mismatch: workspace {workspace_uuid} belongs to tenant "
            f"{owner_tenant}, not {tenant_uuid}; refusing to report scanned=0"
        )


async def backfill_memory_embeddings(
    db: AsyncSession,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    tenant_id: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, int]:
    """Embed every vectorless, searchable memory row reachable via ``db``.

    Returns exact counts: ``scanned`` (eligible candidate ids selected),
    ``updated`` (embedded, published, and committed), ``skipped_no_vector``
    (provider returned no vector), ``skipped_publish_failed`` (index publish
    failed; the column is cleared again so a later run retries the row),
    and ``skipped_ineligible`` (row became deleted/archived/superseded or
    moved out of scope before its locked re-read). Idempotent: rows with an
    embedding are never re-scanned. Deleted/archived/superseded rows are
    excluded: search never returns them, and re-publishing a deleted row's
    vector would both leak it into top_k candidate slots and re-send deleted
    text to the embedding provider.
    """
    from api.middleware.tenant import set_rls_session_vars
    from api.models.schema import Memory
    from api.services.memory_service import _best_effort_embedding

    tenant_uuid = _scope_uuid(tenant_id, "tenant_id")
    workspace_uuid = _scope_uuid(workspace_id, "workspace_id")
    is_postgres = _dialect_name(db) == "postgresql"
    if is_postgres and (tenant_uuid is None or workspace_uuid is None):
        raise ValueError(
            "PostgreSQL backfill requires both tenant_id and workspace_id so "
            "RLS scope and explicit predicates cover the run"
        )

    async def _apply_scope() -> None:
        if tenant_uuid or workspace_uuid:
            await set_rls_session_vars(
                db,
                tenant_id=str(tenant_uuid) if tenant_uuid else None,
                workspace_id=str(workspace_uuid) if workspace_uuid else None,
            )
        await _assert_scope_applied(
            db, is_postgres=is_postgres, tenant_uuid=tenant_uuid, workspace_uuid=workspace_uuid
        )

    await _apply_scope()
    await _assert_scope_target(
        db, is_postgres=is_postgres, tenant_uuid=tenant_uuid, workspace_uuid=workspace_uuid
    )

    scope_filters = _scope_predicates(Memory, tenant_uuid, workspace_uuid)
    candidate_stmt = (
        select(Memory.id)
        .where(*_eligible_predicates(Memory), *scope_filters)
        .order_by(Memory.created_at, Memory.id)
    )
    if limit is not None:
        candidate_stmt = candidate_stmt.limit(limit)
    candidate_ids = list((await db.execute(candidate_stmt)).scalars().all())

    stats = {
        "scanned": len(candidate_ids),
        "updated": 0,
        "skipped_no_vector": 0,
        "skipped_publish_failed": 0,
        "skipped_ineligible": 0,
    }
    if dry_run:
        await db.commit()
        return stats

    # End the selection transaction so GUCs are re-established around each
    # row below (and no read snapshot is held across provider calls).
    await db.commit()

    for row_id in candidate_ids:
        await _apply_scope()
        locked_stmt = select(Memory).where(
            Memory.id == row_id,
            *_eligible_predicates(Memory),
            *scope_filters,
        )
        if is_postgres:
            locked_stmt = locked_stmt.with_for_update()
        row = (await db.execute(locked_stmt)).scalars().first()
        if row is None:
            stats["skipped_ineligible"] += 1
            await db.commit()
            continue

        embedding = await _best_effort_embedding(
            db,
            row.type,
            {"content": row.content, "title": row.title, "summary": row.summary},
            row.user_id,
            row.workspace_id,
        )
        if embedding is None:
            stats["skipped_no_vector"] += 1
            await db.commit()
            continue

        row.embedding = embedding
        # Parity with build_memory: publish to the index primary search reads
        # inside the same row transaction. If the publish fails, clear the
        # column and count skipped_publish_failed so a later run retries the
        # row instead of stranding a column-only row that the primary index
        # never received.
        from api.services.memory_service import publish_memory_vector

        if not await publish_memory_vector(db, row):
            row.embedding = None
            stats["skipped_publish_failed"] += 1
            await db.commit()
            continue

        stats["updated"] += 1
        # Commit per row: the FOR UPDATE lock is held through publication and
        # ends here, matching the commit boundary.
        await db.commit()

    return stats


async def _main_async(
    dry_run: bool,
    limit: int | None,
    tenant_id: str | None = None,
    workspace_id: str | None = None,
) -> None:
    # api.config runs load_dotenv() at import (root .env + apps/api/.env),
    # the same fallback the API itself uses. Import it first, then resolve
    # the URL with the shared normalization so sslmode/postgresql:// URLs work.
    from api.config import normalize_database_url, settings

    raw_db_url = (
        os.environ.get("DATABASE__URL")
        or os.environ.get("DATABASE_URL")
        or getattr(settings, "database__url", "")
        or "sqlite+aiosqlite:///./dev.db"
    ).strip()
    if not raw_db_url:
        raw_db_url = "sqlite+aiosqlite:///./dev.db"
    db_url = normalize_database_url(raw_db_url)

    tenant_id = tenant_id or os.environ.get("BACKFILL_TENANT_ID") or None
    workspace_id = workspace_id or os.environ.get("BACKFILL_WORKSPACE_ID") or None
    # Validate UUID arguments before printing/connecting so a typo fails fast.
    _scope_uuid(tenant_id, "tenant_id")
    _scope_uuid(workspace_id, "workspace_id")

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
            "report scanned=0. Run once per workspace with the runtime "
            "DATABASE__URL credentials."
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
        f"skipped_no_vector={stats['skipped_no_vector']} "
        f"skipped_publish_failed={stats['skipped_publish_failed']} "
        f"skipped_ineligible={stats['skipped_ineligible']}"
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
