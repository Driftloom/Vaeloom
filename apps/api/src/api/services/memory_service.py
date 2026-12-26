import asyncio
import contextlib
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.schema import AgentAction, Memory
from ..schemas.memory import (
    MemoryCreate,
    MemoryImportBatch,
    MemoryQuery,
    MemorySearch,
    MemorySupersedeRequest,
    MemoryUpdate,
)
from ..utils.sanitize import sanitize_text
from .llm_service import LLMProviderError, llm_service
from .memory_type_packs import PackMatch, validate_memory_type


def _to_uuid(value: str | uuid.UUID | None) -> uuid.UUID | None:
    """Coerce a workspace/tenant identifier to UUID, accepting either a UUID or str."""
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError):
        return None


def _context_tenant_id() -> uuid.UUID | None:
    """The tenant of the current request or worker context, if there is one.

    Read from ``TenantContext``, which ``TenantMiddleware`` populates on every
    request path and the queue worker and Temporal activities populate for
    their own scopes.
    """
    return _context_identity("tenant_id")


def _context_workspace_id() -> uuid.UUID | None:
    """The workspace of the current request or worker context, if there is one."""
    return _context_identity("workspace_id")


def _context_user_id() -> uuid.UUID | None:
    """The user of the current request or worker context, if there is one."""
    return _context_identity("user_id")


def _context_identity(key: str) -> uuid.UUID | None:
    try:
        from ..middleware.tenant import TenantContext

        getter = {
            "tenant_id": TenantContext.get_tenant_id,
            "workspace_id": TenantContext.get_workspace_id,
            "user_id": TenantContext.get_user_id,
        }
        return _to_uuid(getter[key]())
    except Exception:
        # No context is not an error here: the caller may be running outside a
        # request (a script, a test) and the row simply carries no identity.
        return None


async def _session_tenant_id(db: AsyncSession) -> uuid.UUID | None:
    """The tenant the session's RLS scope is currently set to, if any.

    The last fallback, for the caller that has neither an explicit tenant nor a
    request context: the worker and tool-executor paths open their sessions
    through ``database.scoped_session``, which resolves the tenant and puts it
    in the ``app.tenant_id`` GUC without touching ``TenantContext`` -- the
    contextvar is a request-path concept and those paths do not have one.

    This matters because the ``memories`` row-level policy (migration 0036)
    compares the row's ``tenant_id`` against that same GUC. A row written under
    a scope whose tenant it does not carry is rejected by the policy, so
    reading the GUC is the difference between a row that lands and one that
    does not.

    PostgreSQL only, and best-effort: SQLite has no ``current_setting``, and a
    session double has no dialect. Neither is an error -- it just means there
    is no scope to read and the row carries the tenant the caller stated.
    """
    try:
        if db.bind.dialect.name != "postgresql":
            return None
        row = (
            await db.execute(sa_text("SELECT current_setting('app.tenant_id', true)"))
        ).first()
    except Exception:
        return None
    if not row:
        return None
    return _to_uuid(row[0])


def _embedding_provider() -> str:
    """Effective embedding provider, mirroring ``generate_embedding``'s own
    dispatch derivation (``llm_service.py``) so key resolution outside the
    timeout targets the same provider the request will use."""
    if llm_service.embedding_model.startswith(
        "gemini"
    ) or llm_service.embedding_model.startswith("models/embedding") or llm_service.provider in ("google", "gemini"):
        return "google"
    if llm_service.provider == "anthropic":
        return "anthropic"
    return "openai"


async def _best_effort_embedding(
    db: AsyncSession,
    memory_type: str,
    fields: dict[str, Any],
    user_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
) -> Any:
    """Embed a builder-supplied row, or return ``None`` and say so.

    Mirrors ``create_memory``'s contract: 3s cap, broad except, warning log
    -- a provider outage degrades the row to keyword-only search instead of
    failing the caller's write. Two deviations, both deliberate:

    * Text selection is ``content or title or summary`` (``create_memory``'s
      order), so entity rows with only a name still embed meaningfully.
    * Key resolution runs **outside** the timeout and the timed call gets
      ``db=None`` + an explicit key override. BYOK resolution flushes the
      caller's session (``provider_key_service.mark_used``); if the timeout
      cancelled that flush, SQLAlchemy would roll back the caller's whole
      transaction -- earlier writes included. The timeout here must only
      ever cancel the provider HTTP request.

    ``eeo_vault`` rows embed title/summary only: their ``content`` is a
    demographics JSON payload, and blindly embedding it would ship EEO
    self-id data to the provider. The warning log carries the memory type
    and error class only -- titles can contain names (``Profile: Alice``).
    """
    if memory_type == "eeo_vault":
        text = fields.get("title") or fields.get("summary") or ""
    else:
        text = fields.get("content") or fields.get("title") or fields.get("summary") or ""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        prov = _embedding_provider()
        _, key = await llm_service._resolve_api_key(
            prov,
            user_id=str(user_id) if user_id else None,
            workspace_id=str(workspace_id) if workspace_id else None,
            db=db,
        )
        return await asyncio.wait_for(
            llm_service.generate_embedding(
                text,
                user_id=str(user_id) if user_id else None,
                workspace_id=str(workspace_id) if workspace_id else None,
                db=None,
                provider_override=prov,
                api_key_override=key or None,
            ),
            timeout=3.0,
        )
    except Exception as exc:
        logger.warning(
            "Embedding generation failed for %s memory (%s); storing without a vector",
            memory_type,
            type(exc).__name__,
        )
        return None


async def publish_memory_vector(db: AsyncSession, memory: Memory) -> bool:
    """Publish one memory's vector to the index primary search reads.

    The ``memories.embedding`` column alone is only reached by the cosine
    fallback, which runs solely when the vector store returns nothing --
    so a column-only row is invisible whenever any other indexed memory
    hits. Callers that know the row id before INSERT (``build_memory`` with
    an explicit ``id=``) publish pre-flush in the caller's transaction;
    callers whose id is minted at INSERT (memory-agent handler, temporal
    activities) call this after their flush. Metadata mirrors
    ``create_memory``'s upsert exactly. Best-effort: returns ``False`` and
    logs at debug on any store failure, never raising into the caller.
    """
    if not getattr(memory, "embedding", None) or getattr(memory, "id", None) is None:
        return False
    try:
        from ..infrastructure.vector_store import (
            FallbackVectorStore,
            VectorRecord,
            get_vector_store,
        )

        store = get_vector_store()
        if isinstance(store, FallbackVectorStore):
            # ``get_vector_store()`` builds a fresh in-memory store per call
            # when VECTOR_STORE=fallback, so a "successful" upsert is gone
            # before the next search. Report failure instead so callers (the
            # backfill in particular) keep the row retryable.
            logger.debug(
                "Vector store is ephemeral in-memory fallback; not publishing memory vector"
            )
            return False

        # Savepoint: on PostgreSQL a failed INSERT aborts the whole
        # transaction, and catching the exception does not un-abort it --
        # without begin_nested, an index outage would discard the caller's
        # memory/entity writes too, not just skip indexing. The savepoint
        # rolls back only the upsert; the caller's transaction survives.
        async with db.begin_nested():
            await store.upsert(
                [
                    VectorRecord(
                        id=str(memory.id),
                        vector=memory.embedding,
                        metadata={
                            "source_type": "memory",
                            "source_id": str(memory.id),
                            "workspace_id": str(memory.workspace_id) if memory.workspace_id else "",
                            "tenant_id": str(memory.tenant_id) if memory.tenant_id else "",
                            "title": memory.title or "",
                        },
                    )
                ],
                session=db,
            )
        return True
    except Exception as exc:
        logger.debug("Vector store upsert bypassed or failed: %s", type(exc).__name__)
        return False


async def unpublish_memory_vector(db: AsyncSession, memory_id: str | uuid.UUID | None) -> bool:
    """Remove one memory's entry from the primary vector index, best-effort.

    Counterpart to ``publish_memory_vector`` for content changes and deletions:
    an index entry that is not removed keeps ranking the old text even after
    the row's column is cleared. Wrapped in a savepoint so a store outage
    cannot abort the caller's transaction, and returns ``False`` instead of
    raising.
    """
    if memory_id is None:
        return False
    try:
        from ..infrastructure.vector_store import get_vector_store

        store = get_vector_store()
        async with db.begin_nested():
            await store.delete([str(memory_id)], session=db)
        return True
    except Exception as exc:
        logger.debug("Vector store delete bypassed or failed: %s", type(exc).__name__)
        return False


async def refresh_memory_vector(db: AsyncSession, memory: Memory) -> bool:
    """Keep a mutated memory's column and primary-index entry in step.

    Existing-row writers used to set ``content`` and clear ``embedding = None``.
    That left three holes: the primary index still held the creation-time
    vector, the cosine fallback stopped seeing the row at all, and the new text
    was never embedded. Call this *after* all fields the embedding depends on
    (``content``/``title``/``summary``) have been assigned.

    The provider call is best-effort (same 3s cap as ``build_memory``). On an
    embedding or publish failure the column is cleared and the stale index
    entry is removed, so the row degrades to keyword-only search rather than
    ranking on outdated text.
    """
    fields: dict[str, Any] = {
        "content": memory.content if isinstance(memory.content, (str, type(None))) else str(memory.content),
        "title": memory.title,
        "summary": memory.summary,
    }
    embedding = await _best_effort_embedding(
        db,
        memory.type,
        fields,
        memory.user_id,
        memory.workspace_id,
    )
    memory.embedding = embedding
    if not embedding:
        await unpublish_memory_vector(db, memory.id)
        return False
    published = await publish_memory_vector(db, memory)
    if not published:
        memory.embedding = None
        await unpublish_memory_vector(db, memory.id)
        return False
    return True


async def build_memory(
    db: AsyncSession,
    *,
    memory_type: str,
    user_id: str | uuid.UUID | None = None,
    workspace_id: str | uuid.UUID | None = None,
    tenant_id: str | uuid.UUID | None = None,
    pack_match: PackMatch | None = None,
    **fields: Any,
) -> Memory:
    """Construct a ``Memory`` whose type is legal under an active domain pack.

    THE ONLY SANCTIONED WAY TO BUILD A ``Memory`` OUTSIDE THIS MODULE.

    Migration 0068 dropped ``ck_memories_type_valid``, so the registry lookup
    below is the only guard on ``memories.type``. Until this helper existed
    that guard was reachable from exactly one place -- ``create_memory`` -- and
    twenty-two other production writers built ``Memory(...)`` directly and
    bypassed it. Any string could reach the column, and the rows those writers
    created carried no ``type_pack_slug``, so they were unattributable to the
    pack that should have legalised them.

    Calling this instead of the constructor gives every writer the same three
    guarantees: the type is legal under an active pack, the row names the pack
    that legalised it, and a caller-supplied status is inside the declared
    vocabulary. The third matters because a status outside the vocabulary does
    not merely mislabel a row -- it hides it from every filtered read, whose
    default admits only the declared values. A typo there is silent data loss,
    which is worth a rejection rather than a bad label.

    The identity falls back to the request context when the caller does not
    state it, and then to the session's own RLS scope. That matters for the
    ``memories`` row-level policy (migration 0036), which compares
    ``tenant_id`` against the session's ``app.tenant_id`` GUC: a row that
    carries the tenant its session was scoped under matches the scope the
    write is evaluated under, by construction.

    This helper deliberately does **not** set the RLS session variables. The
    session's scope is the caller's business, established before the service
    was reached; a row builder that could widen it would let a caller write
    outside the scope its own request was admitted under. A row whose identity
    disagrees with the session scope is rejected by the policy -- fail-closed,
    which is the right outcome.

    ``pack_match`` is for the one caller that has already resolved the pack --
    ``import_memories``, which validates the whole batch before writing any of
    it so a bad type cannot leave a partial import behind. Every other caller
    leaves it unset and the type is validated here.
    """
    match = pack_match if pack_match is not None else await validate_memory_type(db, memory_type)
    supplied_status = fields.get("status")
    if supplied_status is not None:
        # Refuse, do not coerce. A caller that says "ACTIVE" believes it is
        # writing an active row; quietly rewriting it would hide the caller's
        # own bug behind a working write. No default is added here either --
        # when no status is supplied the column default applies, exactly as
        # before this guarantee existed.
        fields["status"] = _validate_status(supplied_status)
    resolved_tenant = (
        _to_uuid(tenant_id)
        or _context_tenant_id()
        or await _session_tenant_id(db)
    )
    resolved_workspace = _to_uuid(workspace_id) or _context_workspace_id()
    resolved_user = _to_uuid(user_id) or _context_user_id()
    # Fourth guarantee (added 2026-12-09): a caller that supplies no
    # ``embedding=`` gets a best-effort vector, generated here -- after
    # validation, so an illegal type never costs a provider call. Callers
    # that already embedded (ingestion pipeline, import_memories) pass the
    # kwarg explicitly, including ``None`` to decline, and are respected.
    # Without this, 22 of 25 writers produced vectorless rows that the
    # primary vector search silently misses (see README "Known limits").
    if "embedding" not in fields:
        fields["embedding"] = await _best_effort_embedding(
            db, memory_type, fields, resolved_user, resolved_workspace
        )
    memory = Memory(
        type=memory_type,
        tenant_id=resolved_tenant,
        user_id=resolved_user,
        workspace_id=resolved_workspace,
        # Provenance from the pack that legalised the type -- never a literal
        # slug, or every row would be attributed to the career pack after a
        # second domain ships.
        type_pack_slug=match.slug,
        type_pack_version=match.version,
        **fields,
    )
    # Publish pre-flush when the caller supplied the id (the builder cannot
    # know an id the column default will mint at INSERT -- those callers
    # publish post-flush via publish_memory_vector themselves).
    if fields.get("id") is not None:
        await publish_memory_vector(db, memory)
    return memory


# The status vocabulary the system itself writes (``active`` from create,
# ``READY``/``PROCESSING`` from ingestion stages, ``superseded`` from the
# supersede path, ``deleted`` from every delete path) plus ``archived``, the one
# status only a user chooses (bulk archive on the memory page). Membership is
# exact-match: ``"ACTIVE"`` is the *documents* vocabulary and on a memory would
# render it invisible to every filtered view, whose default admits only
# ``active``/``READY``/``PROCESSING`` -- a typo here is silent data loss, not a
# bad label.
MEMORY_STATUSES: frozenset[str] = frozenset(
    {"active", "archived", "deleted", "superseded", "READY", "PROCESSING"}
)


class MemoryStatusRejected(ValueError):
    """A caller-supplied memory status outside ``MEMORY_STATUSES``.

    Mirrors ``MemoryTypeRejected`` (``memory_type_packs.py:70``): a dedicated
    class so ``except MemoryStatusRejected -> 422`` is honest rather than a
    catch-all for every ``ValueError`` the write paths can raise.
    """


def _validate_status(value: str) -> str:
    if value not in MEMORY_STATUSES:
        raise MemoryStatusRejected(
            f"Unknown memory status {value!r}; expected one of: "
            + ", ".join(sorted(MEMORY_STATUSES))
        )
    return value


class MemoryService:
    async def _record_taxonomy_change(
        self,
        db: AsyncSession,
        *,
        memory_id: uuid.UUID,
        from_type: str,
        to_type: str,
        taxonomy_version: int,
        content_hash: str | None = None,
        migration_wave: str = "CONT-P12",
        pack_slug: str | None = None,
        pack_version: int | None = None,
    ) -> None:
        """Append one provenance row to `memory_taxonomy_ledger`.

        Without this the ledger table (migration 0027) was never written, so the
        expand-contract taxonomy change had no audit trail. Best-effort: provenance
        must never fail the user's write. Only ids, type names and a checksum are
        stored -- never memory content.

        ``pack_slug``/``pack_version`` record *which pack revision authorised this
        remap* (migration 0068's ``metadata`` column). They are what make the
        ledger an append-only record rather than a log of type names: once a pack
        is re-versioned, "the type changed" is no longer answerable from the
        taxonomy alone, and a ledger that cannot name the authorising pack is
        indistinguishable from one that never checked.
        """
        if not from_type or not to_type or from_type == to_type:
            return
        try:
            from ..models.schema import MemoryTaxonomyLedger

            checksum = (content_hash or llm_service.compute_content_hash(f"{from_type}->{to_type}"))[:64]
            db.add(
                MemoryTaxonomyLedger(
                    id=uuid.uuid4(),
                    memory_id=memory_id,
                    from_type=from_type,
                    to_type=to_type,
                    taxonomy_version=taxonomy_version,
                    migration_wave=migration_wave,
                    checksum=checksum,
                    # Omit the keys entirely rather than writing nulls: an absent
                    # pack reference (a caller that did not validate) and a pack
                    # explicitly recorded as unknown are different facts, and a
                    # reader must be able to tell them apart.
                    metadata_=(
                        {
                            "type_pack_slug": pack_slug,
                            "type_pack_version": pack_version,
                        }
                        if pack_slug is not None
                        else None
                    ),
                )
            )
        except Exception as e:
            logger.debug(f"Taxonomy ledger write skipped: {e}")

    async def create_memory(
        self,
        db: AsyncSession,
        dto: MemoryCreate,
        tenant_id: str | None,
        user_id: str | None,
        workspace_id: uuid.UUID | str | None = None,
    ) -> Memory:
        resolved_ws_id = workspace_id or dto.workspace_id
        if resolved_ws_id and isinstance(resolved_ws_id, str):
            with contextlib.suppress(ValueError, TypeError):
                resolved_ws_id = uuid.UUID(resolved_ws_id)
        if db is not None:
            from ..middleware.tenant import set_rls_session_vars
            await set_rls_session_vars(
                db,
                tenant_id=tenant_id,
                workspace_id=str(resolved_ws_id) if resolved_ws_id else None,
                user_id=user_id,
            )

        # 0068 dropped `ck_memories_type_valid`, so this lookup is the only guard
        # on the write path: nothing downstream re-checks `dto.type`. It runs
        # before the embedding call so an illegal type costs a registry read and
        # not an LLM round trip, and its ValueError is the user-facing rejection.
        pack_match = await validate_memory_type(db, dto.type)

        content_for_embedding = dto.content or dto.title or dto.summary or ""
        embedding = None
        if content_for_embedding.strip():
            try:
                embedding = await asyncio.wait_for(
                    llm_service.generate_embedding(
                        content_for_embedding,
                        user_id=user_id,
                        workspace_id=str(resolved_ws_id) if resolved_ws_id else None,
                        db=db,
                    ),
                    timeout=3.0,
                )
            except Exception as exc:
                # Absence is honest; silence is not. Without this a mock or an
                # expired provider key leaves memories vectorless with no signal.
                logger.warning(
                    "Embedding generation failed for memory '%s' (%s); storing without a vector",
                    dto.title,
                    exc,
                )
                embedding = None

        # CONT-P12 expand-contract: taxonomy_version 1 (legacy 6) vs 2 (expanded 22) — no guess
        # Partitioned from the pack that accepted the type, not from
        # `ENTERPRISE_MEMORY_TYPES` (which is derived from the built-in fallback
        # vocabulary): a type a second domain contributes is in neither the
        # canonical 6 nor the career remainder, and stamping that 1 called
        # legacy-canonical on provenance the pack table had already accepted.
        taxonomy_version = 2 if dto.type in pack_match.enterprise_types else 1
        # Lineage: model/prompt/tool/retrieval per CONT-P12-R06 (stored via 0027 lineage JSONB)
        lineage = (dto.metadata or {}).get("lineage") if dto.metadata else None
        if lineage is None:
            lineage = {"model": getattr(dto, "model", None) or "unknown", "taxonomy_version": taxonomy_version, "workspace_id": str(resolved_ws_id) if resolved_ws_id else None}
        derived_summary = dto.summary
        if not derived_summary and dto.content:
            derived_summary = dto.content[:240].strip()

        initial_status = _validate_status(getattr(dto, "status", None) or "active")
        memory = Memory(
            id=uuid.uuid4(),
            type=dto.type,
            domain=dto.domain,
            status=initial_status,
            title=sanitize_text(dto.title),
            summary=sanitize_text(derived_summary),
            content=sanitize_text(dto.content),
            content_hash=llm_service.compute_content_hash(content_for_embedding or ""),
            size=len(content_for_embedding or ""),
            embedding=embedding,
            metadata_=dto.metadata or {},
            tags=dto.tags,
            tenant_id=tenant_id,
            user_id=user_id,
            workspace_id=resolved_ws_id,
            source_type=dto.source_type,
            source_uri=dto.source_uri,
            source_label=dto.source_label,
            connector_id=dto.connector_id,
            supersedes_id=dto.supersedes_id,
            # `deleted_at` stays an exact function of the status on every write
            # path that admits one: the grounding dossier filters on this column
            # alone, so a row created as deleted without it would ground answers.
            deleted_at=datetime.now(UTC) if initial_status == "deleted" else None,
            # Provenance from the pack that legalised the type -- never a literal
            # slug, or every row would be attributed to the career pack after the
            # second domain ships.
            type_pack_slug=pack_match.slug,
            type_pack_version=pack_match.version,
        )
        # Set additive columns if present (SQLAlchemy will ignore on SQLite if missing)
        try:
            memory.taxonomy_version = taxonomy_version
            memory.lineage = lineage
            memory.confidence = 1.0
            memory.contradiction_flags = []
        except Exception:
            pass
        if dto.supersedes_id:
            await self._mark_superseded(db, dto.supersedes_id, tenant_id)
        db.add(memory)
        await db.flush()
        await db.refresh(memory)
        if embedding:
            try:
                from ..infrastructure.vector_store import (
                    VectorRecord,
                    get_vector_store,
                )
                vstore = get_vector_store()
                await vstore.upsert([
                    VectorRecord(
                        id=str(memory.id),
                        vector=embedding,
                        metadata={
                            "source_type": "memory",
                            "source_id": str(memory.id),
                            "workspace_id": str(resolved_ws_id) if resolved_ws_id else "",
                            "tenant_id": tenant_id or "",
                            "title": memory.title or "",
                        },
                    )
                ], session=db)
            except Exception as e:
                logger.debug(f"Vector store upsert bypassed or failed: {e}")
        return memory

    def _memory_conditions(
        self,
        query: MemoryQuery,
        tenant_id: str | None,
        workspace_id: str | None,
        allow_tenant_wide: bool = False,
    ) -> tuple[list[Any], uuid.UUID | None]:
        """Shared WHERE builder for reads of ``memories``.

        The list and the feed's corpus counts must resolve "this workspace"
        identically -- a stat header that silently disagreed with the list it
        sits above would be invisible in both. Returns the conditions plus the
        enforced workspace UUID so callers can set the RLS session vars.
        """
        conditions: list[Any] = []

        # Status handling: default "active" means exclude superseded/deleted unless requested
        if query.status and query.status != "all":
            if query.status == "active":
                if query.include_superseded:
                    conditions.append(Memory.status.in_(["READY", "active", "superseded"]))
                else:
                    conditions.append(Memory.status.in_(["READY", "active"]))
            else:
                conditions.append(Memory.status == query.status)
        elif query.status == "all":
            pass
        else:
            conditions.append(Memory.status.in_(["active", "READY", "PROCESSING"]))

        if query.type:
            conditions.append(Memory.type == query.type)
        if query.domain:
            conditions.append(Memory.domain == query.domain)
        if tenant_id:
            conditions.append(Memory.tenant_id == tenant_id)
        # Enforced workspace scoping (F-03, G-41): authoritative workspace_id from auth context
        # takes precedence over any client-supplied DTO value. Accidental tenant-wide queries are rejected.
        enforced_ws = workspace_id or query.workspace_id
        if not enforced_ws and not allow_tenant_wide:
            raise ValueError("workspace_id is required for memory operations")
        ws_uuid: uuid.UUID | None = None
        if enforced_ws:
            ws_uuid = _to_uuid(enforced_ws)
            if ws_uuid is not None:
                conditions.append(Memory.workspace_id == ws_uuid)
        if query.tags:
            conditions.append(Memory.tags.overlap(query.tags))

        return conditions, ws_uuid

    async def list_memories(
        self,
        db: AsyncSession,
        query: MemoryQuery,
        tenant_id: str | None,
        workspace_id: str | None = None,
        allow_tenant_wide: bool = False,
    ) -> tuple[list[Memory], int]:
        stmt = select(Memory)
        count_stmt = select(func.count(Memory.id))

        conditions, ws_uuid = self._memory_conditions(query, tenant_id, workspace_id, allow_tenant_wide)
        if ws_uuid is not None:
            from ..middleware.tenant import set_rls_session_vars
            await set_rls_session_vars(db, workspace_id=str(ws_uuid))

        stmt = stmt.where(*conditions).order_by(Memory.created_at.desc())
        count_stmt = count_stmt.where(*conditions)

        offset = (query.page - 1) * query.page_size
        stmt = stmt.offset(offset).limit(query.page_size)

        total_result = await db.execute(count_stmt)
        total = total_result.scalar_one()

        result = await db.execute(stmt)
        memories = list(result.scalars().all())

        return memories, total

    async def count_memory_stats(
        self,
        db: AsyncSession,
        tenant_id: str | None,
        workspace_id: str | None,
    ) -> dict[str, int]:
        """Corpus-wide feed stats (F-slice-stats).

        Same universe as the feed's ``total`` (every row, ``status="all"``):
        summing the page slice undercounted superseded/agent-sourced rows
        silently whenever the workspace held more memories than one page.
        """
        query = MemoryQuery(workspace_id=workspace_id, status="all", page=1, page_size=1)
        conditions, ws_uuid = self._memory_conditions(query, tenant_id, workspace_id)
        if ws_uuid is not None:
            from ..middleware.tenant import set_rls_session_vars
            await set_rls_session_vars(db, workspace_id=str(ws_uuid))

        superseded_stmt = select(func.count(Memory.id)).where(
            *conditions, Memory.status == "superseded"
        )
        agent_stmt = select(func.count(Memory.id)).where(
            *conditions,
            (Memory.source_type.like("agent%"))
            | (Memory.source_type.in_(["memory_agent", "organization"])),
        )

        superseded = (await db.execute(superseded_stmt)).scalar_one()
        agent_created = (await db.execute(agent_stmt)).scalar_one()
        return {"superseded": int(superseded), "agent_created": int(agent_created)}

    async def get_memory(
        self,
        db: AsyncSession,
        memory_id: uuid.UUID,
        tenant_id: str | None,
        workspace_id: str | None = None,
    ) -> Memory | None:
        stmt = select(Memory).where(Memory.id == memory_id)
        if tenant_id:
            stmt = stmt.where(Memory.tenant_id == tenant_id)
        # Enforced workspace scoping (F-03)
        if workspace_id:
            ws_uuid = _to_uuid(workspace_id)
            if ws_uuid is not None:
                stmt = stmt.where(Memory.workspace_id == ws_uuid)
        result = await db.execute(stmt)
        return result.scalar_one_or_none()

    async def _mark_superseded(self, db: AsyncSession, superseded_id: uuid.UUID, tenant_id: str | None) -> None:
        stmt = select(Memory).where(Memory.id == superseded_id)
        if tenant_id:
            stmt = stmt.where(Memory.tenant_id == tenant_id)
        result = await db.execute(stmt)
        previous = result.scalar_one_or_none()
        if previous and previous.status not in ("superseded", "deleted"):
            previous.status = "superseded"
            await db.flush()

    async def update_memory(
        self,
        db: AsyncSession,
        memory_id: uuid.UUID,
        dto: MemoryUpdate,
        tenant_id: str | None,
        workspace_id: str | None = None,
    ) -> Memory | None:
        memory = await self.get_memory(db, memory_id, tenant_id, workspace_id)
        if not memory:
            return None

        # Snapshot old state for durable versioning (EXC-P12-03) — tolerate mock Memory objects in tests
        old_state = {
            "title": getattr(memory, "title", None),
            "summary": getattr(memory, "summary", None),
            "content": getattr(memory, "content", None),
            "type": getattr(memory, "type", None),
            "domain": getattr(memory, "domain", None),
            "status": getattr(memory, "status", None),
            "tags": list(getattr(memory, "tags", None) or []),
            "metadata": dict(getattr(memory, "metadata_", None) or {}),
        }

        update_data = dto.model_dump(exclude_unset=True)

        # Status is a closed vocabulary and `deleted_at` an exact function of it.
        # Only enforced when `status` is actually carried: `exclude_unset` again,
        # for the same reason as the type check below -- a row whose stored status
        # predates this vocabulary must stay editable.
        if update_data.get("status") is not None:
            _validate_status(update_data["status"])
            update_data["deleted_at"] = (
                datetime.now(UTC) if update_data["status"] == "deleted" else None
            )

        # 0068 dropped `ck_memories_type_valid`, so this is the only guard on the
        # update path as well -- a PATCH carrying an unrepresentable type would
        # otherwise land unrepresented and unreported. It runs only when `type` is
        # actually being rewritten: `exclude_unset` is the whole point, because
        # re-validating on every patch would make a memory whose stored type
        # predates the registry unpatchable, and refusing to edit a title is not
        # validation, it is data loss wearing a validation error's clothes. Runs
        # before the embedding call so an illegal type costs a registry read.
        pack_match = None
        if update_data.get("type") is not None:
            pack_match = await validate_memory_type(db, update_data["type"])
            # Re-attribute the row to the pack whose vocabulary now describes it;
            # otherwise a remapped type keeps the old revision stamped on it.
            update_data["type_pack_slug"] = pack_match.slug
            update_data["type_pack_version"] = pack_match.version

        if "content" in update_data and update_data["content"] is not None:
            update_data["content"] = sanitize_text(update_data["content"])
            content_for_embedding = update_data.get("content") or memory.content or ""
            if content_for_embedding.strip():
                try:
                    update_data["embedding"] = await llm_service.generate_embedding(
                        content_for_embedding,
                        user_id=str(memory.user_id) if memory.user_id else None,
                        workspace_id=str(memory.workspace_id) if memory.workspace_id else None,
                        db=db,
                    )
                except LLMProviderError as exc:
                    # Keep the previous vector: a real vector of the prior text
                    # beats both a fabricated one and a silent no-op.
                    logger.warning(
                        "Embedding regeneration failed for memory '%s' (%s); keeping the previous vector",
                        memory.id,
                        exc,
                    )
                update_data["content_hash"] = llm_service.compute_content_hash(content_for_embedding)
                update_data["size"] = len(content_for_embedding)

        if update_data.get("supersedes_id") and str(update_data["supersedes_id"]) != str(memory.id):
            await self._mark_superseded(db, update_data["supersedes_id"], tenant_id)

        for key, value in update_data.items():
            setattr(memory, key, value)

        # Taxonomy provenance: a type remap is exactly what the ledger exists to record.
        new_type = update_data.get("type")
        if pack_match is not None and new_type != old_state.get("type"):
            await self._record_taxonomy_change(
                db,
                memory_id=memory.id,
                from_type=str(old_state.get("type") or ""),
                to_type=str(new_type),
                taxonomy_version=2 if new_type in pack_match.enterprise_types else 1,
                content_hash=getattr(memory, "content_hash", None),
                # Guarded by `pack_match is not None` on the line above, so the
                # authorising pack is always known here rather than inferred.
                pack_slug=pack_match.slug,
                pack_version=pack_match.version,
            )

        # Durable version row BEFORE flush so single flush persists both (keeps test flush count=1)
        try:
            new_state = {
                "title": getattr(memory, "title", None),
                "summary": getattr(memory, "summary", None),
                "content": getattr(memory, "content", None),
                "type": getattr(memory, "type", None),
                "domain": getattr(memory, "domain", None),
                "status": getattr(memory, "status", None),
                "tags": list(getattr(memory, "tags", None) or []),
                "metadata": dict(getattr(memory, "metadata_", None) or {}),
            }
            from .memory_versioning import persist_version

            await persist_version(
                memory_id=memory.id,
                old_state=old_state,
                new_state=new_state,
                workspace_id=str(memory.workspace_id) if memory.workspace_id else None,
                created_by=str(memory.user_id) if memory.user_id else None,
                db=db,
            )
        except Exception:
            pass
        await db.flush()
        await db.refresh(memory)
        return memory

    async def delete_memory(
        self,
        db: AsyncSession,
        memory_id: uuid.UUID,
        tenant_id: str | None,
        workspace_id: str | None = None,
    ) -> bool:
        memory = await self.get_memory(db, memory_id, tenant_id, workspace_id)
        if not memory:
            return False
        memory.status = "deleted"
        memory.deleted_at = datetime.now(UTC)
        await db.flush()
        try:
            from ..infrastructure.vector_store import get_vector_store
            vstore = get_vector_store()
            await vstore.delete([str(memory_id)], session=db)
        except Exception:
            pass
        return True

    async def search_memories(
        self,
        db: AsyncSession,
        dto: MemorySearch,
        tenant_id: str | None,
        workspace_id: str | None = None,
        allow_tenant_wide: bool = False,
    ) -> list[tuple[Memory, float]]:
        target_ws = workspace_id or getattr(dto, "workspace_id", None)
        if not target_ws and not allow_tenant_wide:
            raise ValueError("workspace_id is required for memory operations")

        strategy = getattr(dto, "strategy", "hybrid") or "hybrid"
        include_superseded = getattr(dto, "include_superseded", False)
        status_filter = [Memory.status.in_(["active", "superseded"])] if include_superseded else [Memory.status == "active"]

        vector_results: list[tuple[Memory, float]] = []
        if strategy in ("hybrid", "vector"):
            content_for_embedding = dto.query
            query_embedding = await llm_service.generate_embedding(content_for_embedding)

            # Primary: query configured vector store polymorphically
            try:
                from ..infrastructure.vector_store import get_vector_store
                vstore = get_vector_store()
                filters: dict[str, Any] = {}
                if target_ws:
                    filters["workspace_id"] = str(target_ws)
                elif tenant_id:
                    # FallbackVectorStore.search raises on an unscoped query:
                    # "vector search must specify tenant_id or workspace_id filter".
                    # Passing only source_type below tripped that guard, so every
                    # tenant-scoped-but-not-workspace-scoped search failed here,
                    # was swallowed by the except at the bottom of this block, and
                    # silently degraded to the cosine query. Widen the scope rather
                    # than the exception.
                    filters["tenant_id"] = str(tenant_id)
                # The embeddings table is shared with document_chunk rows, which carry
                # placeholder source_ids. Without this filter they consume top_k slots
                # and are then silently discarded by the Memory lookup below.
                filters["source_type"] = "memory"
                if not (target_ws or tenant_id):
                    # Neither scope is available. The guard would reject this, and
                    # the cosine fallback below is the correct path, so skip the
                    # round trip instead of provoking a guaranteed exception.
                    raise ValueError("no tenant or workspace scope for vector search")
                vrecords = await vstore.search(
                    query_vector=query_embedding, limit=dto.top_k, filters=filters or None, session=db
                )
                if vrecords:
                    mem_ids = [_to_uuid(r.metadata.get("source_id") or r.id) for r in vrecords if _to_uuid(r.metadata.get("source_id") or r.id)]
                    if mem_ids:
                        # Re-apply the caller's visibility rules. The vector store has no
                        # notion of status, so superseded/deleted rows would otherwise be
                        # returned even when include_superseded=False.
                        lookup_conditions: list[Any] = [Memory.id.in_(mem_ids), *status_filter]
                        if tenant_id:
                            lookup_conditions.append(Memory.tenant_id == tenant_id)
                        if target_ws:
                            ws_uuid = _to_uuid(target_ws)
                            if ws_uuid is not None:
                                lookup_conditions.append(Memory.workspace_id == ws_uuid)
                        if dto.type:
                            lookup_conditions.append(Memory.type == dto.type)
                        res = await db.execute(select(Memory).where(*lookup_conditions))
                        mem_map = {m.id: m for m in res.scalars().all()}
                        scored: list[tuple[Memory, float]] = []
                        for rec in vrecords:
                            mid = _to_uuid(rec.metadata.get("source_id") or rec.id)
                            mem = mem_map.get(mid)
                            if mem is None:
                                continue
                            # Use the real cosine distance when the store provides it;
                            # never fabricate a constant relevance score.
                            dist = rec.metadata.get("distance")
                            if isinstance(dist, (int, float)):
                                score = max(0.0, min(1.0, 1.0 - float(dist)))
                            else:
                                score = 0.0
                            scored.append((mem, score))
                        vector_results = scored
            except Exception as e:
                logger.debug(f"Vector store search failed or bypassed: {e}")

            if not vector_results:
                try:
                    stmt = select(Memory, func.cosine_distance(Memory.embedding, query_embedding).label("distance"))
                    conditions = list(status_filter) + [Memory.embedding.isnot(None)]
                    if tenant_id:
                        conditions.append(Memory.tenant_id == tenant_id)
                    # Enforced workspace scoping (F-03, G-41)
                    if target_ws:
                        ws_uuid = _to_uuid(target_ws)
                        if ws_uuid is not None:
                            conditions.append(Memory.workspace_id == ws_uuid)
                    if dto.type:
                        conditions.append(Memory.type == dto.type)
                    if dto.domain:
                        conditions.append(Memory.domain == dto.domain)
                    if dto.tags:
                        conditions.append(Memory.tags.overlap(dto.tags))

                    stmt = stmt.where(*conditions)
                    if dto.threshold is not None:
                        stmt = stmt.where(func.cosine_distance(Memory.embedding, query_embedding) <= (1.0 - dto.threshold))
                    stmt = stmt.order_by(func.cosine_distance(Memory.embedding, query_embedding)).limit(dto.top_k)

                    result = await db.execute(stmt)
                    rows = result.all()
                    if rows:
                        vector_results = [(row[0], float(1.0 - row[1])) for row in rows]
                except Exception as e:
                    logger.debug(f"Cosine distance search failed or unsupported on this dialect: {e}")

        # If pure vector strategy requested and results found, return them
        if strategy == "vector" and vector_results:
            return vector_results

        # Keyword text search across the indexed textual columns (title/summary).
        # ``Memory.content`` is Fernet-encrypted at rest (non-deterministic IV per
        # write), so an ILIKE bind against it can never match — the content arm
        # that used to sit here was silently dead. Content-only hits come from
        # the decrypted scan below.
        pattern = f"%{dto.query}%"
        words = [w.strip() for w in dto.query.split() if len(w.strip()) > 2]
        match_expr = or_(
            Memory.title.ilike(pattern),
            Memory.summary.ilike(pattern),
        )
        if words and len(words) > 1:
            word_conditions = [
                or_(
                    Memory.title.ilike(f"%{w}%"),
                    Memory.summary.ilike(f"%{w}%"),
                )
                for w in words
            ]
            match_expr = or_(match_expr, and_(*word_conditions))

        fallback_stmt = select(Memory).where(
            *status_filter,
            match_expr,
        )
        if target_ws:
            ws_uuid = _to_uuid(target_ws)
            if ws_uuid is not None:
                fallback_stmt = fallback_stmt.where(Memory.workspace_id == ws_uuid)
        if tenant_id:
            fallback_stmt = fallback_stmt.where(Memory.tenant_id == tenant_id)
        if dto.type:
            fallback_stmt = fallback_stmt.where(Memory.type == dto.type)
        fallback_stmt = fallback_stmt.limit(dto.top_k)
        fb_res = await db.execute(fallback_stmt)
        fb_mems = list(fb_res.scalars().all())

        # Content matching is done here, on decrypted rows, because the column is
        # ciphertext in SQL. The scan is ordered recent-first and is deliberately
        # not truncated: the old unordered ``limit(100)`` window silently dropped
        # every content-only match past the workspace's first 100 rows.
        if len(fb_mems) < dto.top_k and target_ws:
            content_stmt = (
                select(Memory)
                .where(
                    *status_filter,
                    Memory.workspace_id == _to_uuid(target_ws),
                )
                .order_by(Memory.updated_at.desc(), Memory.id)
            )
            if tenant_id:
                content_stmt = content_stmt.where(Memory.tenant_id == tenant_id)
            if dto.type:
                content_stmt = content_stmt.where(Memory.type == dto.type)
            c_res = await db.execute(content_stmt)
            existing_ids = {m.id for m in fb_mems}
            q_lower = dto.query.lower()
            for m in c_res.scalars().all():
                if m.id not in existing_ids:
                    c_text = (m.content or "").lower()
                    if q_lower in c_text or (words and any(w.lower() in c_text for w in words)):
                        fb_mems.append(m)
                        existing_ids.add(m.id)
                        if len(fb_mems) >= dto.top_k:
                            break

        text_results = [(m, 0.90 if dto.query.lower() in m.title.lower() else 0.75) for m in fb_mems]

        if strategy == "keyword":
            return text_results

        # Hybrid strategy: Reciprocal Rank Fusion (RRF)
        if not vector_results:
            return text_results
        if not text_results:
            return vector_results

        # RRF formula: score(d) = sum(1 / (60 + rank))
        rrf_scores: dict[uuid.UUID, float] = {}
        mem_lookup: dict[uuid.UUID, Memory] = {}

        for rank, (mem, _) in enumerate(vector_results, start=1):
            mem_lookup[mem.id] = mem
            rrf_scores[mem.id] = rrf_scores.get(mem.id, 0.0) + (1.0 / (60.0 + rank))

        for rank, (mem, _) in enumerate(text_results, start=1):
            mem_lookup[mem.id] = mem
            rrf_scores[mem.id] = rrf_scores.get(mem.id, 0.0) + (1.0 / (60.0 + rank))

        sorted_mems = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)[:dto.top_k]
        max_rrf = sorted_mems[0][1] if sorted_mems else 1.0
        fused = [
            (mem_lookup[mid], min(0.98, max(0.65, (score / max_rrf) * 0.98)))
            for mid, score in sorted_mems
        ]
        return fused

    async def supersede_memory(
        self,
        db: AsyncSession,
        memory_id: uuid.UUID,
        dto: MemorySupersedeRequest,
        tenant_id: str | None,
        workspace_id: str | None = None,
        user_id: str | None = None,
    ) -> Memory | None:
        """Supersede an existing memory with immutable revision provenance (ENT-P12 Task 4).

        The previous memory is preserved in status='superseded' with updated_at timestamp.
        A new successor memory is created with supersedes_id pointer, content hash,
        recalculated embeddings, and an immutable audit trail.
        """
        old_memory = await self.get_memory(db, memory_id, tenant_id, workspace_id)
        if not old_memory:
            return None

        # 1. Snapshot old state for durable versioning
        old_state = {
            "title": getattr(old_memory, "title", None),
            "summary": getattr(old_memory, "summary", None),
            "content": getattr(old_memory, "content", None),
            "type": getattr(old_memory, "type", None),
            "domain": getattr(old_memory, "domain", None),
            "status": getattr(old_memory, "status", None),
            "tags": list(getattr(old_memory, "tags", None) or []),
            "metadata": dict(getattr(old_memory, "metadata_", None) or {}),
        }

        # 2. Guard the type before touching anything. A supersede is a write and
        # can carry a type of the caller's choosing, so the registry guards it
        # too -- but only when a *new* type is actually supplied. Re-validating
        # an inherited type would make every supersede of a memory written before
        # the registry impossible, which is the same mistake `update_memory`
        # avoids by validating only what was set. It runs before the status
        # mutation below so a rejection leaves no half-applied supersession.
        pack_match = (
            await validate_memory_type(db, dto.type)
            if dto.type is not None and dto.type != old_memory.type
            else None
        )

        # Provenance for the successor, which is NOT the same question as "which
        # pack did the caller newly supply?". When the caller supplied a new
        # type, `pack_match` is the authority. When the type is inherited
        # (`dto.type` absent, or equal to the old row's), the predecessor's own
        # stamp is -- otherwise a supersede of a backfilled row would blank the
        # `career`/1 that 0068 put there and the successor would be the only
        # link in the chain with no attributable vocabulary.
        #
        # This is the divergence the whole-branch review flagged: on the SAME
        # input, `update_memory` re-validates and re-stamps, while supersede
        # previously passed `type_pack_slug=None`. Two writers of one field
        # disagreeing is not an accepted asymmetry; the asymmetry here is only
        # justified between *supplying* and *inheriting* a type.
        if pack_match is not None:
            successor_slug = pack_match.slug
            successor_version = pack_match.version
        else:
            successor_slug = getattr(old_memory, "type_pack_slug", None)
            successor_version = getattr(old_memory, "type_pack_version", None)

        # 3. Mark old memory as superseded
        old_memory.status = "superseded"
        old_memory.updated_at = datetime.now(UTC)

        # 4. Create successor memory record
        new_title = dto.title if dto.title is not None else old_memory.title
        new_summary = dto.summary if dto.summary is not None else old_memory.summary
        new_content = dto.content if dto.content is not None else old_memory.content
        if new_content:
            new_content = sanitize_text(new_content)
        new_type = dto.type or old_memory.type
        new_domain = dto.domain or old_memory.domain
        new_tags = dto.tags if dto.tags is not None else list(old_memory.tags or [])

        merged_meta = dict(getattr(old_memory, "metadata_", None) or {})
        if dto.metadata:
            merged_meta.update(dto.metadata)
        merged_meta["supersession_reason"] = dto.reason
        merged_meta["superseded_from_id"] = str(old_memory.id)
        merged_meta["superseded_at"] = datetime.now(UTC).isoformat()
        if user_id:
            merged_meta["superseded_by_user_id"] = str(user_id)

        content_for_embedding = new_content or new_summary or new_title or ""
        embedding = None
        if content_for_embedding.strip():
            with contextlib.suppress(LLMProviderError):
                embedding = await llm_service.generate_embedding(
                    content_for_embedding,
                    user_id=str(user_id) if user_id else (str(old_memory.user_id) if old_memory.user_id else None),
                    workspace_id=str(workspace_id) if workspace_id else (str(old_memory.workspace_id) if old_memory.workspace_id else None),
                    db=db,
                )

        new_memory = Memory(
            id=uuid.uuid4(),
            type=new_type,
            domain=new_domain,
            status="active",
            title=new_title,
            summary=new_summary,
            content=new_content,
            content_hash=llm_service.compute_content_hash(content_for_embedding),
            size=len(content_for_embedding),
            embedding=embedding,
            metadata_=merged_meta,
            tags=new_tags,
            tenant_id=_to_uuid(tenant_id) if tenant_id else old_memory.tenant_id,
            user_id=_to_uuid(user_id) if user_id else old_memory.user_id,
            workspace_id=_to_uuid(workspace_id) if workspace_id else old_memory.workspace_id,
            source_type="correction",
            source_label=f"Superseded #{str(old_memory.id)[:8]}: {dto.reason[:60]}",
            supersedes_id=old_memory.id,
            # From the pack that legalised the type: the one the caller just
            # supplied a new one for, or the predecessor's own stamp when the
            # type was inherited. Never a literal slug.
            type_pack_slug=successor_slug,
            type_pack_version=successor_version,
        )
        db.add(new_memory)

        # 4b. Taxonomy provenance — a supersede can remap the type, which is
        # exactly the event the ledger exists to record.
        if pack_match is not None:
            await self._record_taxonomy_change(
                db,
                memory_id=old_memory.id,
                from_type=str(getattr(old_memory, "type", None) or ""),
                to_type=str(new_type),
                taxonomy_version=2 if new_type in pack_match.enterprise_types else 1,
                content_hash=new_memory.content_hash,
                # Same: this branch only runs when the caller supplied a NEW type,
                # so `pack_match` is the pack that authorised the remap.
                pack_slug=pack_match.slug,
                pack_version=pack_match.version,
            )

        # 5. Durable versioning
        new_state = {
            "title": new_memory.title,
            "summary": new_memory.summary,
            "content": new_memory.content,
            "type": new_memory.type,
            "domain": new_memory.domain,
            "status": "active",
            "tags": list(new_memory.tags or []),
            "metadata": dict(new_memory.metadata_ or {}),
            "supersedes_id": str(old_memory.id),
            "reason": dto.reason,
        }
        try:
            from .memory_versioning import persist_version

            await persist_version(
                memory_id=old_memory.id,
                old_state=old_state,
                new_state={"status": "superseded", "superseded_by": str(new_memory.id), "reason": dto.reason},
                workspace_id=str(old_memory.workspace_id) if old_memory.workspace_id else None,
                created_by=str(user_id) if user_id else None,
                db=db,
            )
            await persist_version(
                memory_id=new_memory.id,
                old_state={},
                new_state=new_state,
                workspace_id=str(new_memory.workspace_id) if new_memory.workspace_id else None,
                created_by=str(user_id) if user_id else None,
                db=db,
            )
        except Exception:
            pass

        # 6. Record agent action / audit event
        try:
            action = AgentAction(
                id=uuid.uuid4(),
                agent_name="human_correction",
                action_type="memory_superseded",
                input_ref=str(old_memory.id),
                output_ref=str(new_memory.id),
                status="completed",
                tenant_id=_to_uuid(tenant_id) if tenant_id else old_memory.tenant_id,
                workspace_id=_to_uuid(workspace_id) if workspace_id else old_memory.workspace_id,
                metadata_={"reason": dto.reason},
            )
            db.add(action)
        except Exception:
            pass

        await db.flush()

        # 7. Sync the vector store. Without this the successor is unreachable by
        # vector search (corrections silently fail) and the predecessor's vector
        # keeps ranking even though it is now 'superseded'.
        try:
            from ..infrastructure.vector_store import (
                VectorRecord,
                get_vector_store,
            )

            vstore = get_vector_store()
            new_ws = _to_uuid(workspace_id) if workspace_id else old_memory.workspace_id
            if embedding:
                await vstore.upsert(
                    [
                        VectorRecord(
                            id=str(new_memory.id),
                            vector=embedding,
                            metadata={
                                "source_type": "memory",
                                "source_id": str(new_memory.id),
                                "workspace_id": str(new_ws) if new_ws else "",
                                "tenant_id": str(new_memory.tenant_id) if new_memory.tenant_id else "",
                                "title": new_memory.title or "",
                            },
                        )
                    ],
                    session=db,
                )
            # Purge the superseded vector so stale content cannot outrank the
            # correction it was replaced by.
            await vstore.delete([str(old_memory.id)], session=db)
        except Exception as e:
            logger.debug(f"Vector store sync on supersede bypassed or failed: {e}")

        await db.refresh(new_memory)
        return new_memory

    async def export_memories(
        self,
        db: AsyncSession,
        workspace_id: str | uuid.UUID,
        tenant_id: str | None,
        include_superseded: bool = False,
    ) -> list[Memory]:
        """Export all memories for a workspace with lineage & audit metadata (CONT-P07)."""
        ws_uuid = _to_uuid(workspace_id)
        if not ws_uuid:
            return []
        stmt = select(Memory).where(Memory.workspace_id == ws_uuid)
        if tenant_id:
            stmt = stmt.where(Memory.tenant_id == tenant_id)
        if not include_superseded:
            stmt = stmt.where(Memory.status == "active")
        else:
            stmt = stmt.where(Memory.status != "deleted")
        stmt = stmt.order_by(desc(Memory.created_at))
        res = await db.execute(stmt)
        return list(res.scalars().all())

    async def import_memories(
        self,
        db: AsyncSession,
        batch: MemoryImportBatch,
        tenant_id: str | None,
        user_id: str | None,
    ) -> tuple[int, int, int, list[uuid.UUID]]:
        """Batch import memories with hash deduplication and workspace RLS isolation."""
        ws_uuid = _to_uuid(batch.workspace_id)
        imported_ids: list[uuid.UUID] = []
        skipped_count = 0
        error_count = 0

        # Validate the whole batch before writing any of it.
        #
        # The loop below builds each row through `build_memory`, so without this
        # an import could carry a type no active pack declares and the
        # registry's guarantee would hold only for the three non-import write
        # paths. Validating first is also what makes the batch atomic:
        # validating as we go would leave partial rows behind whenever a later
        # item failed, which is worse than refusing the whole batch -- the
        # caller can retry the good rows knowing nothing landed.
        #
        # The matches are kept, not discarded: they are the pack that legalised
        # each type, and stamping them on the row is what makes an imported
        # memory attributable to a pack revision rather than to nothing.
        #
        # Raises `MemoryTypeRejected`, which the router maps to 422. A batch with
        # one bad type is a client mistake and must not burn the error budget.
        pack_matches: dict[str, PackMatch] = {}
        for item in batch.memories:
            if item.type:
                pack_matches[item.type] = await validate_memory_type(db, item.type)

        existing_hashes = set()
        if batch.deduplicate_by_hash and ws_uuid:
            stmt = select(Memory.content_hash).where(
                Memory.workspace_id == ws_uuid,
                Memory.status != "deleted",
            )
            res = await db.execute(stmt)
            existing_hashes = set(res.scalars().all())

        for item in batch.memories:
            try:
                title = item.title or (item.summary[:60] if item.summary else "Imported Memory")
                content = item.content or item.summary or title
                content_for_embedding = content or ""
                chash = llm_service.compute_content_hash(content_for_embedding)

                if batch.deduplicate_by_hash and chash in existing_hashes:
                    skipped_count += 1
                    continue

                embedding = None
                if content_for_embedding.strip():
                    with contextlib.suppress(LLMProviderError):
                        embedding = await llm_service.generate_embedding(
                            content_for_embedding,
                            user_id=str(user_id) if user_id else None,
                            workspace_id=str(ws_uuid) if ws_uuid else None,
                            db=db,
                        )

                mem = await build_memory(
                    db,
                    memory_type=item.type or "note",
                    # Already validated above, in one batch-wide pass.
                    pack_match=pack_matches.get(item.type or "note"),
                    user_id=user_id,
                    workspace_id=ws_uuid,
                    id=uuid.uuid4(),
                    domain=item.domain,
                    status="active",
                    title=title,
                    summary=item.summary,
                    content=sanitize_text(content),
                    content_hash=chash,
                    size=len(content_for_embedding),
                    embedding=embedding,
                    metadata_=dict(item.metadata or {}),
                    tags=list(item.tags or []),
                    tenant_id=_to_uuid(tenant_id) if tenant_id else None,
                    source_type=item.source_type or "import",
                    source_label=item.source_label or "Batch Import",
                )
                db.add(mem)
                imported_ids.append(mem.id)
                existing_hashes.add(chash)
            except Exception:
                error_count += 1

        await db.flush()
        return len(imported_ids), skipped_count, error_count, imported_ids

    async def bulk_status(
        self,
        db: AsyncSession,
        memory_ids: list[uuid.UUID],
        status: str,
        workspace_id: str | uuid.UUID,
        tenant_id: str | None,
    ) -> list[uuid.UUID]:
        """Atomically update status across multiple workspace memories."""
        _validate_status(status)
        ws_uuid = _to_uuid(workspace_id)
        if not ws_uuid or not memory_ids:
            return []
        stmt = select(Memory).where(
            Memory.id.in_(memory_ids),
            Memory.workspace_id == ws_uuid,
        )
        if tenant_id:
            stmt = stmt.where(Memory.tenant_id == tenant_id)
        res = await db.execute(stmt)
        mems = list(res.scalars().all())
        updated: list[uuid.UUID] = []
        now = datetime.now(UTC)
        for m in mems:
            m.status = status
            m.updated_at = now
            # Exact function of the status, both directions: a restore that left
            # the stamp behind kept the row invisible to the grounding dossier
            # (the only reader of this column) forever.
            m.deleted_at = now if status == "deleted" else None
            updated.append(m.id)
        await db.flush()
        return updated

    async def bulk_tag(
        self,
        db: AsyncSession,
        memory_ids: list[uuid.UUID],
        add_tags: list[str],
        remove_tags: list[str],
        workspace_id: str | uuid.UUID,
        tenant_id: str | None,
    ) -> list[uuid.UUID]:
        """Batch update tags across multiple memories in a workspace."""
        ws_uuid = _to_uuid(workspace_id)
        if not ws_uuid or not memory_ids:
            return []
        stmt = select(Memory).where(
            Memory.id.in_(memory_ids),
            Memory.workspace_id == ws_uuid,
        )
        if tenant_id:
            stmt = stmt.where(Memory.tenant_id == tenant_id)
        res = await db.execute(stmt)
        mems = list(res.scalars().all())
        updated: list[uuid.UUID] = []
        now = datetime.now(UTC)
        for m in mems:
            current_tags = set(m.tags or [])
            if add_tags:
                current_tags.update(add_tags)
            if remove_tags:
                current_tags.difference_update(remove_tags)
            m.tags = list(current_tags)
            m.updated_at = now
            updated.append(m.id)
        await db.flush()
        return updated


memory_service = MemoryService()


async def retrieve_grounding_dossier(
    workspace_id: str | uuid.UUID | None,
    query: str,
    db: AsyncSession,
    limit: int = 5,
) -> tuple[str, list[dict[str, Any]]]:
    """
    Retrieve relevant workspace memories and vault documents as background context
    and return structured dossier metadata for UI inspectability.
    """
    if not workspace_id or not query:
        return "", []

    try:
        import uuid as _uuid

        from sqlalchemy import or_, select

        from ..models.schema import Document, Memory

        ws_uuid = _uuid.UUID(str(workspace_id)) if not isinstance(workspace_id, _uuid.UUID) else workspace_id

        # 1. Extract meaningful query terms (strip punctuation, skip common question stop words)
        _stop_words = {
            "what", "when", "where", "which", "who", "whom", "whose", "why", "how",
            "tell", "write", "about", "does", "have", "with", "this", "that", "these",
            "those", "from", "your", "mine", "some", "more", "then", "into", "also",
            "show", "find", "give", "please", "could", "would", "should", "been", "were",
            "the", "and", "for", "are", "did"
        }
        cleaned_tokens = [w.strip("?!.,;:\"'()[]{}").lower() for w in query.split()]
        terms = [t for t in cleaned_tokens if len(t) >= 3 and t not in _stop_words]
        if not terms:
            terms = [t for t in cleaned_tokens if len(t) >= 3]

        mem_stmt = (
            select(Memory)
            .where(Memory.workspace_id == ws_uuid)
            .where(Memory.deleted_at.is_(None))
        )
        if terms:
            word_filters = [
                or_(
                    Memory.title.ilike(f"%{t}%"),
                    Memory.summary.ilike(f"%{t}%"),
                )
                for t in terms[:5]
            ]
            mem_stmt = mem_stmt.where(or_(*word_filters))

        mem_stmt = mem_stmt.order_by(Memory.updated_at.desc(), Memory.created_at.desc()).limit(limit)
        mem_res = await db.execute(mem_stmt)
        memories = mem_res.scalars().all()

        # 2. Search relevant workspace documents (uploaded documents, resumes, markdown vault notes)
        doc_stmt = (
            select(Document)
            .where(Document.workspace_id == ws_uuid)
            .where(Document.deleted_at.is_(None))
        )
        if terms:
            doc_filters = [
                or_(
                    Document.path.ilike(f"%{t}%"),
                    Document.summary.ilike(f"%{t}%"),
                )
                for t in terms[:5]
            ]
            doc_stmt = doc_stmt.where(or_(*doc_filters))

        doc_stmt = doc_stmt.order_by(Document.updated_at.desc(), Document.created_at.desc()).limit(limit)
        doc_res = await db.execute(doc_stmt)
        documents = doc_res.scalars().all()

        if not memories and not documents:
            return "", []

        dossier_items: list[dict[str, Any]] = []
        context_lines = [
            "[Background Context from Workspace Memories & Vault Notes]",
            "[COGNITIVE PRECEDENCE DIRECTIVE]: Grounding Documents represent current authoritative facts. Inspect and ground on Active Grounding Documents first. Dynamic Memories represent user preferences and background; do not allow historical memory to override active documents.",
        ]

        # Active Grounding Documents FIRST (Claude-style authoritative grounding)
        if documents:
            context_lines.append("\n### 📄 Active Grounding Documents (Authoritative)")
            for d in documents:
                snippet = (d.summary or "").strip()[:350]
                title = d.path.rsplit("/", 1)[-1] if d.path else "Document"
                context_lines.append(f"- Active Document ({title}): {snippet}")
                dossier_items.append({
                    "id": str(d.id),
                    "title": title,
                    "snippet": snippet,
                    "source": "vault",
                    "score": 0.95,
                    "updatedAt": d.updated_at.isoformat() if getattr(d, "updated_at", None) else None,
                })

        # Dynamic Memories SECOND (ChatGPT-style personalization & memory cards)
        if memories:
            context_lines.append("\n### 🧠 Dynamic Memories (Enrichment)")
            for m in memories:
                snippet = (m.summary or m.content or "").strip()[:250]
                context_lines.append(f"- Memory ({m.type or 'fact'}): {m.title} — {snippet}")
                dossier_items.append({
                    "id": str(m.id),
                    "title": m.title,
                    "snippet": snippet,
                    "source": "memory",
                    "score": 0.82,
                    "updatedAt": m.updated_at.isoformat() if getattr(m, "updated_at", None) else None,
                })

        return "\n".join(context_lines), dossier_items
    except Exception as e:
        logger.debug(f"Failed to retrieve grounding dossier: {e}")
        return "", []


async def retrieve_memory_and_vault_context(
    workspace_id: str | uuid.UUID | None,
    query: str,
    db: AsyncSession,
    limit: int = 5,
) -> str:
    """
    Retrieve relevant workspace memories and vault notes as background context
    for chat queries.
    """
    bg_context, _ = await retrieve_grounding_dossier(workspace_id, query, db, limit=limit)
    return bg_context

