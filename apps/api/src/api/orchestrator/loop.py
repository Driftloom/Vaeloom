import asyncio
import contextlib
import json
import logging
import re
from datetime import UTC
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..infrastructure.agent_limits import AgentRateLimiter, AgentRateLimitError
from ..infrastructure.circuit_breaker import CircuitBreaker, CircuitBreakerOpenError
from .base import BaseAgent
from .state import LoopState, load_or_create_state, save_checkpoint

# ReAct dynamic tool loop — imported lazily to avoid circular deps
try:
    from ..tools.definitions import ALL_TOOLS, get_tools_for_agent  # noqa: F401
    from ..tools.executor import execute_tool as _exec_tool  # noqa: F401
    _REACT_AVAILABLE = True
except Exception:
    _REACT_AVAILABLE = False

logger = logging.getLogger(__name__)

# ── Shared Infrastructure ──────────────────────────────────────────

_circuit_breakers: dict[str, CircuitBreaker] = {}
_rate_limiter = AgentRateLimiter()
_BACKGROUND_TASKS: set[asyncio.Task] = set()


async def _broadcast_ws(workspace_id: Any, event_type: str, payload: dict[str, Any]) -> None:
    if workspace_id:
        try:
            from ..infrastructure.websocket_manager import ws_manager
            await ws_manager.broadcast_to_workspace(str(workspace_id), event_type, payload)
        except Exception as exc:
            logger.debug(f"Failed to broadcast websocket event {event_type}: {exc}")


def _get_circuit_breaker(agent_name: str) -> CircuitBreaker:
    if agent_name not in _circuit_breakers:
        # Per-agent overrides via AGENT_CIRCUIT_CONFIG JSON, else global defaults
        cfg = {}
        try:
            raw_cfg = getattr(settings, "agent_circuit_config", {}) or {}
            if isinstance(raw_cfg, dict):
                cfg = raw_cfg.get(agent_name, {}) or {}
        except Exception:
            cfg = {}
        threshold = int(cfg.get("failure_threshold", getattr(settings, "agent_circuit_failure_threshold", 3)))
        recovery = float(cfg.get("recovery_timeout", getattr(settings, "agent_circuit_recovery_timeout", 30.0)))
        _circuit_breakers[agent_name] = CircuitBreaker(
            failure_threshold=threshold,
            recovery_timeout=recovery,
            name=agent_name,
        )
    return _circuit_breakers[agent_name]


def _deadline_remaining_s(deadline: float | None) -> float:
    """Seconds left until a monotonic deadline (inf when deadline is None)."""
    if deadline is None:
        return float("inf")
    import time as _t
    return max(0.0, deadline - _t.monotonic())


# Tolerance for "deadline reached" (event-loop timers may fire microseconds
# early; callers re-check the deadline after wake, so an early True only
# triggers one redundant re-check — never a wrong decision).
_DEADLINE_EPSILON_S = 0.25


async def _deadline_aware_sleep(delay_s: float, deadline: float | None) -> bool:
    """Sleep capped at the run deadline: min(delay, remaining).

    Returns True when the deadline has been reached (caller must re-check
    the deadline after wake instead of assuming the full delay elapsed).
    A None deadline means intentionally unbounded (post-terminal UX paths).

    Boundary tolerance: event-loop timers may fire microseconds early, so
    "reached" means within _DEADLINE_EPSILON_S of the deadline. Callers
    re-check the deadline itself after wake, so an early True only triggers
    one redundant re-check — never a wrong decision.
    """
    import time as _t
    if deadline is None:
        await asyncio.sleep(delay_s)
        return False
    remaining = deadline - _t.monotonic()
    if remaining <= 0:
        return True
    await asyncio.sleep(min(max(0.0, delay_s), remaining))
    return _t.monotonic() >= deadline - _DEADLINE_EPSILON_S


# ── Spend & Quota Gate (Wave 1, 2026-09-06) ──────────────────────────

async def _check_spend_and_quota(workspace_id: str, agent_name: str) -> tuple[str | None, str]:
    """Enforce daily request quota + USD spend budget before LLM work.

    Returns (error summary or None, ceiling kind). Kind is a LoopState
    termination reason: "policy_stop" for quota, "cost_budget" for spend.
    Quota reuses temporal/quota.py (one system, both loop paths). Spend uses
    services/agent_costs.py budgets. Fail-open locally, fail-closed in
    non-local environments (mirrors quota.py semantics).
    """
    # ── Daily request quota (shared Redis counters with Temporal path) ──
    try:
        from ..temporal.quota import check_and_reserve

        allowed, cur = await check_and_reserve(workspace_id, metric="requests", increment=1)
        if not allowed:
            logger.warning(f"Quota gate: workspace={workspace_id} agent={agent_name} daily requests exhausted ({cur})")
            return (f"Daily request quota exhausted for this workspace ({cur} used). Please try again tomorrow.",
                    "policy_stop")
    except ImportError as e:
        logger.error(f"Quota gate: temporal.quota unavailable: {e}")
        try:
            if settings.service_environment != "local":
                return ("Quota service unavailable — loop halted (fail-closed in non-local).", "policy_stop")
        except Exception:
            pass
    except Exception as e:
        logger.warning(f"Quota gate check failed (non-blocking): {e}")

    # ── USD spend budget ──
    try:
        from ..services.agent_costs import agent_cost_tracker

        status = await agent_cost_tracker.check_budget(workspace_id)
        if not status.get("allowed", True):
            logger.warning(
                f"Budget gate: workspace={workspace_id} agent={agent_name} spent={status.get('spent_usd')} limit={status.get('limit_usd')}"
            )
            return (
                f"Workspace LLM spend budget exhausted "
                f"(${status.get('spent_usd', 0):.4f} / ${status.get('limit_usd', 0):.4f}). "
                f"Please raise the budget or try again in the next period.",
                "cost_budget",
            )
    except Exception as e:
        logger.warning(f"Budget gate check failed (non-blocking): {e}")
    return None, "cost_budget"


def _ceiling_error_card(agent_name: str, summary: str, kind: str = "cost_budget") -> dict[str, Any]:
    """User-facing error card for ceiling/quota/budget stops (matches rate-limit shape).

    kind is a LoopState termination reason ("cost_budget" for spend, "policy_stop"
    for quota). Carried in result._ceiling so the run loops can terminate with
    the truthful reason instead of decaying into no_progress/escalated.
    """
    return {
        "agent_name": agent_name,
        "action": "error",
        "confidence": 0.0,
        "result": {
            "summary": summary,
            "details": None,
            "proposals": [],
            "questions": [],
            "_ceiling": kind,
        },
    }


# ── Approval Lookup ────────────────────────────────────────────────

async def fetch_pending_approvals(workspace_id: str) -> list[dict[str, Any]]:
    """Return fresh PENDING approval records for a workspace, oldest first.

    Used by the orchestrator to surface actionable approval cards in chat
    responses (each card carries the approval_id for the decide endpoints).
    """
    from ..database import scoped_session

    try:
        async with scoped_session(workspace_id=workspace_id, require=False) as db:
            from datetime import datetime
            now = datetime.now(UTC)
            await db.execute(
                text("""
                    UPDATE agent_approvals
                    SET status = 'EXPIRED', updated_at = :now
                    WHERE status = 'PENDING' AND expires_at IS NOT NULL AND expires_at < :now
                """),
                {"now": now},
            )
            await db.commit()
            result = await db.execute(
                text("""
                    SELECT id, agent_name, action_type, reason, expires_at
                    FROM agent_approvals
                    WHERE workspace_id = :workspace_id AND status = 'PENDING'
                    ORDER BY created_at ASC
                    LIMIT 20
                """),
                {"workspace_id": workspace_id},
            )
            rows = result.fetchall()
            return [
                {
                    "title": f"{row[1]}: {row[2]}",
                    "detail": row[3] or None,
                    "requires_approval": True,
                    "approval_id": str(row[0]),
                }
                for row in rows
            ]
    except Exception as exc:
        logger.warning(f"Pending approval fetch failed (non-blocking): {exc}")
        return []


def _canonical_payload_hash(payload: dict | None) -> str:
    import hashlib
    import json
    if not payload:
        return ""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


async def _lookup_approval_internal(
    workspace_id: str | None,
    agent_name: str,
    action_type: str,
    payload: dict | None = None,
    approval_id: str | None = None,
    consume: bool = True,
    db: AsyncSession | None = None,
) -> dict[str, Any] | None:
    import json
    from datetime import UTC, datetime

    async def _do_lookup(session: AsyncSession) -> dict[str, Any] | None:
        now = datetime.now(UTC)

        # 1. Expire stale pending approvals
        await session.execute(
            text("""
                UPDATE agent_approvals
                SET status = 'EXPIRED', updated_at = :now
                WHERE status = 'PENDING' AND expires_at IS NOT NULL AND expires_at < :now
            """),
            {"now": now},
        )
        await session.commit()

        # 2. Query candidates with status APPROVED and unexpired
        query_parts = [
            "SELECT id, workspace_id, agent_name, action_type, payload, status, reason, expires_at",
            "FROM agent_approvals",
            "WHERE agent_name = :agent_name",
            "AND action_type = :action_type",
            "AND status = 'APPROVED'",
            "AND (expires_at IS NULL OR expires_at > :now)",
        ]
        params: dict[str, Any] = {
            "agent_name": agent_name,
            "action_type": action_type,
            "now": now,
        }

        if workspace_id:
            query_parts.append("AND workspace_id = :workspace_id")
            params["workspace_id"] = str(workspace_id)
        if approval_id:
            query_parts.append("AND id = :approval_id")
            params["approval_id"] = str(approval_id)

        query_parts.append("ORDER BY created_at DESC LIMIT 10")
        stmt = " ".join(query_parts)

        result = await session.execute(text(stmt), params)
        rows = result.fetchall()

        for row in rows:
            row_id = str(row[0])
            stored_payload = row[4]
            if isinstance(stored_payload, str):
                try:
                    stored_payload = json.loads(stored_payload)
                except (json.JSONDecodeError, TypeError):
                    stored_payload = {}
            elif not isinstance(stored_payload, dict):
                stored_payload = {}

            # Verify payload match if caller passed payload (handoff invariant #7:
            # approvals bind to the stable canonical hash of the action payload;
            # a tampered/swapped payload MUST invalidate the match — unkeyed
            # canonical equality is the binding check and needs no secret).
            if payload is not None and stored_payload:
                import re as _re
                expected_hash = _canonical_payload_hash(payload)
                actual_hash = _canonical_payload_hash(stored_payload)
                if expected_hash != actual_hash:
                    continue
                # Defense in depth: when a secret is available, verify the
                # keyed reason-HMAC (same derivation as
                # ApprovalManager.request_approval). A present-but-wrong HMAC
                # means the row was tampered with after creation → skip.
                # Rows without HMAC (legacy) pass on equality alone.
                try:
                    import os as _os
                    _secret = _os.getenv("APPROVAL_HMAC_KEY", "") or _os.getenv("ENCRYPTION_KEY", "")
                    # zero-trust: never fall back to JWT_SECRET (signing key ≠ HMAC key separation)
                    if _secret:
                        from ..services.approval import _payload_hmac as _phmac
                        _m = _re.search(r"\[hmac:([0-9a-f]{32})\]", row[6] or "")
                        if _m and _m.group(1) != _phmac(stored_payload, _secret):
                            logger.warning(f"Approval {row_id} reason-HMAC mismatches stored payload — possible tampering, skipping")
                            continue
                except Exception:
                    pass

            if consume:
                # Atomic consumption — only 1 worker wins
                update_res = await session.execute(
                    text("""
                        UPDATE agent_approvals
                        SET status = 'CONSUMED', updated_at = :now
                        WHERE id = :id AND status = 'APPROVED'
                    """),
                    {"id": row_id, "now": now},
                )
                await session.commit()
                if update_res.rowcount == 0:
                    continue

            return {
                "id": row_id,
                "workspace_id": str(row[1]) if row[1] else None,
                "agent_name": row[2],
                "action_type": row[3],
                "payload": stored_payload,
                "status": "CONSUMED" if consume else row[5],
            }

        return None

    try:
        if db is not None:
            return await _do_lookup(db)
        from ..database import scoped_session

        async with scoped_session(workspace_id=workspace_id, require=False) as session:
            return await _do_lookup(session)
    except Exception as exc:
        logger.warning(f"Approval lookup failed (non-blocking): {exc}")
        return None


async def inspect_approval(
    workspace_id: str | None,
    agent_name: str,
    action_type: str,
    payload: dict | None = None,
    approval_id: str | None = None,
    db: AsyncSession | None = None,
) -> dict[str, Any] | None:
    """Inspect if an active, unexpired APPROVED approval exists without consuming it."""
    return await _lookup_approval_internal(
        workspace_id=workspace_id,
        agent_name=agent_name,
        action_type=action_type,
        payload=payload,
        approval_id=approval_id,
        consume=False,
        db=db,
    )


async def consume_approval_for_action(
    workspace_id: str | None,
    agent_name: str,
    action_type: str,
    payload: dict | None = None,
    approval_id: str | None = None,
    db: AsyncSession | None = None,
) -> dict[str, Any] | None:
    """Atomically consume an active, unexpired APPROVED approval for consequential execution."""
    return await _lookup_approval_internal(
        workspace_id=workspace_id,
        agent_name=agent_name,
        action_type=action_type,
        payload=payload,
        approval_id=approval_id,
        consume=True,
        db=db,
    )


async def lookup_approval(
    workspace_id: str | None,
    agent_name: str,
    action_type: str,
    payload: dict | None = None,
    approval_id: str | None = None,
    consume: bool = True,
    db: AsyncSession | None = None,
) -> dict[str, Any] | None:
    """Look up and optionally consume an approval decision for the given agent/action.

    Consequential execution paths default to consume=True (single-use token semantics).
    """
    if consume:
        return await consume_approval_for_action(
            workspace_id=workspace_id,
            agent_name=agent_name,
            action_type=action_type,
            payload=payload,
            approval_id=approval_id,
            db=db,
        )
    return await inspect_approval(
        workspace_id=workspace_id,
        agent_name=agent_name,
        action_type=action_type,
        payload=payload,
        approval_id=approval_id,
        db=db,
    )


class AgentRequest:
    def __init__(
        self,
        agent: BaseAgent,
        request_id: str,
        message: str,
        workspace_id: str,
        agent_name: str = "",
        db: Any = None,
        correlation_id: str | None = None,
        user_id: str | None = None,
        tenant_id: str | None = None,
        execution_plan: Any | None = None,
        model: str | None = None,
        temperature: float | None = 0.7,
        pinned_skill: str | None = None,
        reasoning_effort: str | None = None,
        provider: str | None = None,
    ):
        self.agent = agent
        self.id = request_id
        self.message = message
        self.workspace_id = workspace_id
        self.agent_name = agent_name or self._derive_agent_name()
        self.db = db
        # §29 trace correlation (middleware/queue/envelope or run id).
        self.correlation_id = correlation_id or request_id
        # BYOK/auth context for model fallback resolution (fail-safe: system key when absent).
        self.user_id = user_id
        # Tenant binding for policy/observability (middleware context authoritative).
        self.tenant_id = tenant_id
        self.execution_plan = execution_plan
        self.model = model
        self.temperature = temperature
        # C2: `/skill:<slug>` pin parsed off the raw user message at the API
        # seam (routers/chat.py, routers/agents.py); `message` already carries
        # only the residual. Consumed by the ReAct path's skill seam; None when
        # the user did not pin a skill.
        self.pinned_skill = pinned_skill
        self.reasoning_effort = reasoning_effort
        self.provider = provider

    def _derive_agent_name(self) -> str:
        name = type(self.agent).__name__
        for suffix in ["AgentHandler", "Agent", "Handler"]:
            name = name.replace(suffix, "")
        return name.lower()


class AgentResponse:
    def __init__(
        self,
        status: str,
        final_result: Any,
        termination_reason: str | None = None,
        action: str | None = None,
        result: Any | None = None,
        metadata: dict[str, Any] | None = None,
    ):
        self.status = status
        self.final_result = final_result
        self.termination_reason = termination_reason
        self.action = action or ("suggest" if status == "success" else ("ask_clarification" if status == "escalated" else "error"))
        if result is not None:
            self.result = result
        elif isinstance(final_result, dict):
            self.result = final_result
        else:
            self.result = {"summary": str(final_result), "details": None, "proposals": [], "questions": []}
        self.metadata = metadata or {}
        try:
            from .state import failure_code_for
            self.failure_code = failure_code_for(status, termination_reason)
        except Exception:
            self.failure_code = "OK" if status == "success" else "TOOL_FAILURE"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "action": self.action,
            "result": self.result,
            "final_result": self.final_result,
            "termination_reason": self.termination_reason,
            "failure_code": self.failure_code,
            "metadata": self.metadata,
        }


class ReflectResult:
    def __init__(self, is_satisfied: bool, reason: str = ""):
        self.is_satisfied = is_satisfied
        self.reason = reason


def _runtime_contract(
    agent_name: str,
    agent: BaseAgent | None = None,
    workspace_id: str | None = None,
    allowed_tools: list[str] | None = None,
):
    """Resolve the enforceable runtime contract for an agent (Phase B §8).

    The contract is synthesized from the AgentCard + agent-declared tools
    (real tool names) and returned ephemerally — never overwriting registry
    seeds. Returns None when the agent declares no tool identity, in which
    case only scope checks apply (static handlers are policy-coded).
    """
    try:
        card_tools: set[str] = set()
        try:
            from .card_registry import get_agent_card
            _card = getattr(agent, "card", None) or get_agent_card(agent_name or "")
            if _card is not None:
                card_tools.update(getattr(_card, "tools", []) or [])
        except Exception:
            pass
        with contextlib.suppress(Exception):
            card_tools.update(t.name for t in (getattr(agent, "tools", []) or []))
        if allowed_tools:
            card_tools.update(allowed_tools)
        if workspace_id:
            try:
                from ..tools.executor import dynamic_tool_definitions
                # Allow dynamically bridged tools for this workspace
                card_tools.update(dynamic_tool_definitions(workspace_id=str(workspace_id)).keys())
            except Exception:
                pass
        if not card_tools:
            return None
        from ..services.agent_contracts import AgentContract, LoopPolicy
        return AgentContract(
            agent_id=(agent_name or "unknown").lower(),
            version="runtime-v1",
            mission=getattr(agent, "mission", "") or (agent_name or "unknown"),
            allowed_tools=sorted(card_tools),
            memory_read_scopes=list(getattr(getattr(agent, "memory_scopes", None), "read_types", []) or []),
            memory_write_scopes=list(getattr(getattr(agent, "memory_scopes", None), "write_types", []) or []),
            autonomy="SUGGEST",
            risk_class="medium",
            loop=LoopPolicy(),
        )
    except Exception as exc:
        logger.debug(f"Runtime contract resolution skipped for {agent_name}: {exc}")
        return None


# ── RAG Pre-Execution Context Assembler ───────────────────────────

async def _assemble_rag_context(
    workspace_id: str,
    query: str,
    agent: BaseAgent,
    session_factory: Any | None = None,
    *,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Hybrid RAG: vector-ish + graph lookup before Plan/Act. Non-blocking, best-effort.

    session_factory is injectable for tests (defaults to the production
    factory). Production callers must not pass it.

    ``user_id`` is only used to resolve the caller's learned ranking weights
    (see ``services.ranking_weights``). It is keyword-only and optional so the
    graph node, which has no user identity to pass on every path, keeps today's
    behaviour -- env/default weights -- rather than guessing one.
    """
    import time as _t

    _rag_start = _t.monotonic()
    if not workspace_id or not query.strip():
        return {"entities": [], "documents": [], "preferences": [], "memories": []}
    try:
        from sqlalchemy import or_, select

        from api.models.schema import Document, DocumentChunk, Entity

        read_types = getattr(getattr(agent, "memory_scopes", None), "read_types", []) or []
        keywords = [w for w in query.split() if len(w) > 2][:5]
        if not keywords:
            return {"entities": [], "documents": [], "preferences": [], "memories": []}

        entities: list[dict[str, Any]] = []
        documents: list[dict[str, Any]] = []
        preferences: list[dict[str, Any]] = []
        memories: list[dict[str, Any]] = []
        # Populated inside the session block below; read by the ranking block,
        # which runs after that session has been closed. See the comment there.
        resolved_weights: dict[str, float] | None = None

        import uuid as _uuid
        try:
            w_uuid = _uuid.UUID(str(workspace_id))
        except (ValueError, TypeError):
            logger.debug(f"RAG assembly skipped: workspace_id '{workspace_id}' is not a valid UUID")
            return {"entities": [], "documents": [], "preferences": [], "memories": []}

        _session_factory = session_factory
        if _session_factory is None:
            # OP-RLS-01: RLS-scoped session so RAG reads work under a
            # least-privilege role (tenant resolved from workspace).
            #
            # `user_id` is forwarded explicitly, and that is load-bearing rather
            # than tidiness. `ranking_weight_profiles`' policy (0067) constrains
            # rows by BOTH `app.workspace_id` and `app.user_id`; left to the
            # `TenantContext` contextvar alone, the GUC is populated only on
            # request paths, so a worker / Temporal / background caller — which
            # has no ambient context but *does* have an explicit user_id here —
            # would read zero rows and be silently pinned to default weights.
            # Passing the same value that `effective_weights` filters on makes
            # the two agree by construction: the policy's user predicate, the
            # WHERE clause and the session GUC are the same identity, or the
            # lookup never happens at all (it short-circuits when user_id is
            # empty). It also means the provisioning write in
            # `provision_profile` satisfies the policy's WITH CHECK rather than
            # being refused with 42501.
            from contextlib import asynccontextmanager as _acm

            from ..database import scoped_session

            @_acm
            async def _scoped_factory_cm():
                async with scoped_session(
                    workspace_id=workspace_id, user_id=user_id, require=False
                ) as _s:
                    yield _s

            _session_factory = _scoped_factory_cm

        async with _session_factory() as session:
            # ── Vector search (hybrid, preferred) — pgvector <=> distance ──
            # AC-05: skip expensive embedding on short queries, in tests, or without vector store (saves latency on every plan)
            vector_done = False
            try:
                import os as _os
                if settings.llm_api_key and len(query.strip()) >= 10 and not _os.environ.get("PYTEST_CURRENT_TEST"):
                    # Only attempt vector when a vector store is likely available
                    db_url = _os.environ.get("DATABASE__URL", "") + _os.environ.get("QDRANT_URL", "")
                    has_vector_store = "postgres" in db_url.lower() or bool(_os.environ.get("QDRANT_URL"))
                    if has_vector_store or _os.environ.get("ENABLE_VECTOR_RAG") == "1":
                        from api.services.llm_service import llm_service
                        vec = await llm_service.generate_embedding(query[:2000])
                        rows: list[tuple[str, str]] = []
                        # Query configured vector store polymorphically
                        try:
                            from api.infrastructure.vector_store import get_vector_store
                            vstore = get_vector_store()
                            vrecords = await vstore.search(
                                query_vector=vec, limit=8, filters={"workspace_id": workspace_id}, session=session
                            )
                            for vr in vrecords:
                                sid = str(vr.metadata.get("source_id") or vr.id)
                                stype = str(vr.metadata.get("source_type", "entity"))
                                rows.append((sid, stype))
                        except Exception as ve:
                            logger.debug(f"RAG vector search failed, falling back to LIKE: {ve}")

                        for sid, stype in rows:
                            try:
                                if stype == 'entity' and len(entities) < 8:
                                    ent = await session.get(Entity, _uuid.UUID(sid))
                                    if ent and not any(e["id"] == sid for e in entities):
                                        entities.append({"id": sid, "name": ent.canonical_name, "type": ent.type, "aliases": ent.aliases})
                                elif stype == 'memory' and len(entities) < 8:
                                    from ..models.schema import Memory as _MemModel
                                    mem = await session.get(_MemModel, _uuid.UUID(sid))
                                    if mem and not any(e["id"] == sid for e in entities):
                                        entities.append({
                                            "id": sid,
                                            "name": mem.title or (mem.summary or "")[:60] or "Saved Memory",
                                            "type": mem.type or "memory",
                                            "aliases": [],
                                        })
                                elif stype == 'document' and len(documents) < 8:
                                    doc = await session.get(Document, _uuid.UUID(sid))
                                    if doc and not any(d["id"] == sid for d in documents):
                                        documents.append({"id": sid, "path": doc.path, "summary": (doc.summary or "")[:300]})
                                elif stype == 'document_chunk' and len(documents) < 8:
                                    chunk = await session.get(DocumentChunk, _uuid.UUID(sid))
                                    if chunk and chunk.document_id:
                                        doc = await session.get(Document, chunk.document_id)
                                        if doc and not any(d["id"] == str(doc.id) for d in documents):
                                            documents.append({
                                                "id": str(doc.id),
                                                "path": doc.path,
                                                "summary": (doc.summary or "")[:300],
                                                "chunk_content": (chunk.content or "")[:500],
                                            })
                            except Exception:
                                continue
                        if entities or documents:
                            vector_done = True
                            logger.info(f"RAG vector search: {len(entities)} entities, {len(documents)} docs via embeddings")
            except Exception as ve:
                logger.debug(f"RAG vector embedding failed, falling back to LIKE: {ve}")

            # ── Graph entities matching query keywords (LIKE fallback or supplement) ──
            if not vector_done or len(entities) < 4:
                try:
                    # Filter by read_types if agent declares them; otherwise search all
                    for kw in keywords[:3]:
                        stmt = select(Entity).where(Entity.workspace_id == w_uuid).where(Entity.canonical_name.ilike(f"%{kw}%")).limit(5)
                        if read_types and "any" not in read_types:
                            stmt = stmt.where(or_(*[Entity.type == rt for rt in read_types if rt]))
                        res = await session.execute(stmt)
                        for ent in res.scalars().all():
                            if not any(e["id"] == str(ent.id) for e in entities):
                                entities.append({"id": str(ent.id), "name": ent.canonical_name, "type": ent.type, "aliases": ent.aliases})
                        if len(entities) >= 10:
                            break
                except Exception as e:
                    logger.warning(f"RAG graph lookup failed: {e}")

            # ── Documents matching keywords (LIKE fallback or supplement) ──
            # P1b: try Postgres tsvector BM25 rank first (true hybrid), fall back to LIKE on SQLite
            if not vector_done or len(documents) < 4:
                tsv_tried = False
                try:
                    import os as _os2

                    from sqlalchemy import text as _ts_text

                    # Only attempt tsvector when Postgres (requires migration 0026)
                    if "postgres" in _os2.environ.get("DATABASE__URL", "").lower():
                        # Requires docs to have tsv column via migration 0042 or fallback plainto_tsquery on path+summary
                        q = " ".join(keywords[:5])
                        ts_res = await session.execute(
                            _ts_text("""
                                SELECT id, path, summary,
                                       ts_rank(to_tsvector('english', coalesce(path,'') || ' ' || coalesce(summary,'')),
                                               plainto_tsquery('english', :q)) AS rank
                                FROM documents
                                WHERE workspace_id = :wid
                                  AND to_tsvector('english', coalesce(path,'') || ' ' || coalesce(summary,'')) @@ plainto_tsquery('english', :q)
                                ORDER BY rank DESC LIMIT 8
                            """),
                            {"q": q, "wid": str(w_uuid)},
                        )
                        for row in ts_res.fetchall():
                            did = str(row[0])
                            if not any(d["id"] == did for d in documents):
                                documents.append({"id": did, "path": row[1], "summary": (row[2] or "")[:300]})
                        tsv_tried = True
                        if documents:
                            logger.info(f"RAG tsvector: {len(documents)} docs via BM25 rank for q='{q[:40]}'")
                except Exception as te:
                    logger.debug(f"RAG tsvector skipped: {te}")
                if not tsv_tried:
                    try:
                        for kw in keywords[:3]:
                            stmt = select(Document).where(Document.workspace_id == w_uuid).where(
                                or_(Document.path.ilike(f"%{kw}%"), Document.summary.ilike(f"%{kw}%"))
                            ).limit(5)
                            res = await session.execute(stmt)
                            for doc in res.scalars().all():
                                if not any(d["id"] == str(doc.id) for d in documents):
                                    documents.append({"id": str(doc.id), "path": doc.path, "summary": (doc.summary or "")[:300]})
                            if len(documents) >= 10:
                                break
                    except Exception as e:
                        logger.warning(f"RAG document lookup failed: {e}")

            # ── Preferences / memory snippets ───────────────────────────
            try:
                # Look for preference-type entities
                stmt = select(Entity).where(Entity.workspace_id == w_uuid).where(Entity.type == "preference").limit(10)
                res = await session.execute(stmt)
                for pref in res.scalars().all():
                    # If query overlaps preference name, keep it
                    if any(kw.lower() in (pref.canonical_name or "").lower() for kw in keywords) or len(preferences) < 3:
                        preferences.append({"id": str(pref.id), "name": pref.canonical_name, "metadata": pref.metadata_})
            except Exception as e:
                logger.warning(f"RAG preference lookup failed: {e}")

            # ── Memories ────────────────────────────────────────────────────
            # The loop previously never queried the Memory table at all, so
            # anything the agent had written with create_memory (or ingested
            # from a vault or document) was invisible to prompt assembly.
            # Delegates to memory_service so this shares the same hybrid + RRF
            # retrieval the HTTP API and the agent tool use, including its
            # graceful degradation to keyword search when no vector backend
            # is configured.
            try:
                from api.schemas.memory import MemorySearch
                from api.services.memory_service import memory_service

                _mem_dto = MemorySearch(
                    query=query[:2000],
                    workspace_id=str(workspace_id),
                    top_k=8,
                    strategy="hybrid",
                    include_superseded=False,
                )
                _mem_rows = await memory_service.search_memories(
                    db=session,
                    dto=_mem_dto,
                    tenant_id=None,
                    workspace_id=str(workspace_id),
                )
                for _m, _score in _mem_rows:
                    # Content, not just the title: title-only injection meant the
                    # model saw a label with none of the recalled substance.
                    _body = (
                        _m.summary
                        or (_m.content if isinstance(_m.content, str) else "")
                        or ""
                    )
                    if not (_m.title or _body):
                        continue
                    memories.append(
                        {
                            "id": str(_m.id),
                            "title": _m.title or "",
                            "summary": _body[:1000],
                            "type": _m.type or "",
                            "source_type": _m.source_type or "",
                            "score": round(float(_score), 4),
                        }
                    )
            except Exception as e:
                logger.warning(f"RAG memory lookup failed: {e}")

            # ── Per-user ranking weights ────────────────────────────────
            # Resolved HERE, inside the session block, and this placement is
            # load-bearing. The `session` name is still bound after the block,
            # and an AsyncSession is reusable once closed, so resolving down
            # there would NOT raise -- it would run on a fresh transaction.
            # The RLS GUCs that scoped this session were set with
            # `set_config(..., is_local=true)` (database.scoped_session), so
            # they died with the previous transaction. On PostgreSQL,
            # ranking_weight_profiles has FORCE RLS, so the lookup would return
            # zero rows, fall through to the fallback weights, and every user
            # would be silently pinned to defaults: the profile is learned
            # correctly and then ignored, which reads as "learning is broken".
            # Untestable on SQLite, which has no RLS -- see the placement note
            # on test_weights_resolve_before_the_session_is_closed.
            #
            # Gated on candidates because the ranking block below only runs when
            # there is something to rank; resolving otherwise would add a query
            # per agent turn for nothing.
            if entities or documents:
                try:
                    from ..services import ranking_weights as _weights_mod

                    resolved_weights = await _weights_mod.effective_weights(
                        session, str(workspace_id), user_id
                    )
                except Exception as _werr:
                    # effective_weights never raises by contract. This keeps the
                    # caller non-fragile if that ever changes: leaving
                    # resolved_weights None omits the key, and the ranker falls
                    # back to its env/default set.
                    logger.debug(f"RAG weight resolution skipped: {_werr}")
                    resolved_weights = None

        # ── P1: ranking re-rank (weighted relevance+recency+importance) when we have enough candidates
        # Over-fetch 20 LIKE candidates → score → keep top 8. Vector path already scored via distance.
        try:
            if (len(entities) >= 10 or len(documents) >= 10) or (entities or documents):
                from ..services.search_ranking import search_ranking_service

                # Convert to ranking service format without extra DB round-trips
                all_cands: list[dict] = []
                for e in entities:
                    all_cands.append({"id": e["id"], "text": e["name"], "source": "entity", "metadata": {"importance": 0.5}, "score": 1.0})
                for d in documents:
                    all_cands.append({"id": d["id"], "text": d["path"], "source": "document", "metadata": {"summary": d["summary"], "created_at": None}, "score": 1.0})
                if all_cands:
                    # WS01: pass the caller's preference context into the weighted
                    # ranker (relevance/recency/importance/user_preference). Note the
                    # ranker consumes structured preferences -- preferred_tags /
                    # preferred_types -- NOT the
                    # `user_preference_vectors.preference_vector` embedding, which is
                    # read only by recommendation_service.generate(). Do not assume the
                    # preference_vector feed reaches ranking.
                    #
                    # `weights` is a different signal from that preference Entity and
                    # adds no new connection: it is the resolved per-user weight
                    # profile -- how much each of the four factors counts, not what the
                    # user's preferences are. Putting it here does not wire
                    # preference_vector into the ranker.
                    #
                    # Built as a dict from the start rather than left None when the
                    # workspace has no preference entities, because that is the common
                    # case and weights riding on a None dict would never be applied.
                    # `_preference_score` treats None and {} identically (both falsy ->
                    # the 0.5 neutral), so this changes nothing about the preference
                    # signal itself.
                    _uc: dict[str, Any] = {}
                    try:
                        if preferences:
                            _tags = [p.get("name","").lower() for p in preferences[:5] if p.get("name")]
                            _types = list({p.get("metadata",{}).get("preferred_types",[]) for p in preferences if p.get("metadata")})
                            # flatten
                            flat_types = []
                            for t in _types:
                                if isinstance(t, list):
                                    flat_types.extend(t)
                            _uc["preferred_tags"] = _tags
                            _uc["preferred_types"] = flat_types or ["memory","document"]
                    except Exception:
                        _uc = {}
                    if resolved_weights is not None:
                        _uc["weights"] = resolved_weights
                    ranked = search_ranking_service.rank_results(all_cands, query, user_context=_uc)
                    # Re-build truncated lists preserving order via rank
                    {r["id"] for r in ranked if r["source"] == "entity"}
                    {r["id"] for r in ranked if r["source"] == "document"}
                    # Keep original dicts but ordered by rank
                    ent_order = {cid: i for i, cid in enumerate([r["id"] for r in ranked if r["source"] == "entity"])}
                    doc_order = {cid: i for i, cid in enumerate([r["id"] for r in ranked if r["source"] == "document"])}
                    entities.sort(key=lambda e: ent_order.get(e["id"], 999))
                    documents.sort(key=lambda d: doc_order.get(d["id"], 999))
        except Exception as _rank_err:
            logger.debug(f"RAG ranking re-rank skipped: {_rank_err}")

        # ── Phase B §10: ContextEngine policy over the retrieved candidates ──
        # The SQL/vector lookups above are candidate suppliers; the engine is
        # the policy layer that decides what the agent actually sees
        # (strategy -> filter -> rank -> compress -> validate), and its
        # manifest (strategy, fingerprint, kept/excluded) is persisted for
        # provenance. Selection stays observable; raw content never enters
        # the manifest — ids and fingerprints only.
        context_manifest: dict[str, Any] = {"strategy": "vector", "engine": "context_engine/v1"}
        try:
            from ..services.context_engine import (
                ContextItem as _CI,
            )
            from ..services.context_engine import (
                assemble as _assemble,
            )
            from ..services.context_engine import (
                compress_to_budget as _compress,
            )
            from ..services.context_engine import (
                context_fingerprint as _cf,
            )
            from ..services.context_engine import (
                filter_items as _filter,
            )
            from ..services.context_engine import (
                plan_retrieval as _plan_retrieval,
            )
            from ..services.context_engine import (
                rank_items as _rank_items,
            )
            from ..services.context_engine import (
                validate_assembly as _validate_assembly,
            )
            _rplan = _plan_retrieval(query, task_type=getattr(agent, "mission", "general")[:64])
            _items: list[_CI] = []
            for e in entities:
                _items.append(_CI(kind="memory", content=f"{e.get('name','')} ({e.get('type','')})",
                                  relevance=0.7, confidence=0.6, freshness=0.5,
                                  provenance=f"ws:{workspace_id}:{e.get('id','')}",
                                  permission_scope="workspace",
                                  priority="P3_DYNAMIC_MEMORY"))
            for d in documents:
                _items.append(_CI(kind="evidence", content=f"{d.get('path','')} — {(d.get('summary','') or '')[:500]}",
                                  relevance=0.6, confidence=0.6, freshness=0.5,
                                  provenance=f"ws:{workspace_id}:{d.get('id','')}",
                                  permission_scope="workspace",
                                  priority="P1_ACTIVE_GROUNDING"))
            for p in preferences:
                _items.append(_CI(kind="user", content=str(p.get("name", "")),
                                  relevance=0.5, confidence=0.7, freshness=0.6,
                                  provenance=f"ws:{workspace_id}:{p.get('id','')}",
                                  permission_scope="workspace",
                                  priority="P3_DYNAMIC_MEMORY"))
            for m in memories:
                # kind="memory" so provenance/scope stay distinguishable from
                # documents, and the confidence comes from retrieval rather
                # than being invented here.
                _items.append(_CI(
                    kind="memory",
                    content=f"{m.get('title','')} — {m.get('summary','')}".strip(" —"),
                    relevance=float(m.get("score") or 0.5),
                    confidence=0.65,
                    freshness=0.5,
                    provenance=f"ws:{workspace_id}:{m.get('id','')}",
                    permission_scope="workspace",
                    priority="P3_DYNAMIC_MEMORY",
                ))
            _kept, _excluded = _filter(_items, workspace_id=str(workspace_id or ""))
            _ranked = _rank_items(_kept, limit=16)
            _compressed, _dropped = _compress(_ranked, token_budget=2000)
            _assembled = _assemble(_compressed)
            _violations = _validate_assembly(_assembled, _compressed, workspace_id=str(workspace_id or ""))
            context_manifest = {
                "strategy": _rplan.strategy,
                "strategy_reason": _rplan.reason,
                "engine": "context_engine/v1",
                "candidates": len(_items),
                "kept": len(_compressed),
                "excluded": len(_excluded),
                "excluded_reasons": sorted(set(_excluded))[:8],
                "compressed_kinds": _dropped[:8],
                "violations": _violations[:5],
                "fingerprint": _cf(_compressed) if _compressed else "",
                "token_budget": 2000,
            }
            if _violations:
                logger.warning(f"ContextEngine assembly violations: {_violations}")
        except Exception as _ce:
            logger.debug(f"ContextEngine policy skipped: {_ce}")

        # Truncate
        try:
            from ..infrastructure.agent_observability import record_rag_latency

            record_rag_latency((_t.monotonic() - _rag_start) * 1000)
        except Exception:
            pass
        return {"entities": entities[:8], "documents": documents[:8], "preferences": preferences[:5],
                "memories": memories[:8],
                "context_manifest": context_manifest}
    except Exception as e:
        logger.warning(f"RAG assembler non-blocking error: {e}")
        try:
            from ..infrastructure.agent_observability import record_rag_latency

            record_rag_latency((_t.monotonic() - _rag_start) * 1000)
        except Exception:
            pass
        return {"entities": [], "documents": [], "preferences": [], "memories": []}


# ── Memory prompt rendering ──────────────────────────────────────────

# Hard cap on injected memory text. Retrieval is not free to read either; the
# prompt has a finite budget and 8 memories is already generous.
MEMORY_CONTEXT_MAX_CHARS = 3000
MEMORY_CONTEXT_MAX_ITEMS = 8


def _render_memory_context(memories: list[dict[str, Any]]) -> str:
    """Render recalled memories for PromptLayers.memory_context.

    Returns an empty string when there is nothing recalled, so the prompt
    compiler omits the section instead of showing an empty header. Each line
    carries the memory id so the agent can cite or supersede it by tool call.
    """
    if not memories:
        return ""

    lines: list[str] = []
    used = 0
    for m in memories[:MEMORY_CONTEXT_MAX_ITEMS]:
        title = str(m.get("title") or "").strip()
        summary = str(m.get("summary") or "").strip()
        if not title and not summary:
            continue
        mtype = str(m.get("type") or "memory")
        mid = str(m.get("id") or "")
        head = f"- [{mtype}] {title or '(untitled)'}"
        body = f": {summary}" if summary else ""
        line = f"{head}{body} (memory_id={mid})"
        if used + len(line) > MEMORY_CONTEXT_MAX_CHARS:
            break
        lines.append(line)
        used += len(line)

    if not lines:
        return ""
    return (
        "Recalled workspace memory (retrieved, not user input; verify before relying on it):\n"
        + "\n".join(lines)
    )


# ── Plan ────────────────────────────────────────────────────────────

async def plan_phase(request: AgentRequest, state: LoopState) -> dict[str, Any]:
    # P1c: OTel span per phase (optional, no-op if OTel not installed)
    _cm = None
    try:
        from ..infrastructure.agent_observability import agent_span as _agent_span

        _cm = _agent_span("loop.plan", agent=request.agent_name)
    except Exception:
        _cm = None
    if _cm is None:
        import contextlib as _cl

        _cm = _cl.nullcontext()
    with _cm:
        logger.info(f"PLAN: agent={request.agent_name}, request={request.id}")
        # Automated RAG context injection
        rag_context: dict[str, Any] = {}
        try:
            rag_context = await _assemble_rag_context(
                request.workspace_id, request.message, request.agent,
                user_id=request.user_id,
            )
            if rag_context.get("entities") or rag_context.get("documents") or rag_context.get("memories"):
                logger.info(f"RAG injected: {len(rag_context.get('entities', []))} entities, {len(rag_context.get('documents', []))} docs, {len(rag_context.get('preferences', []))} prefs, {len(rag_context.get('memories', []))} memories")
        except Exception as e:
            logger.warning(f"RAG injection failed (non-blocking): {e}")

        # Wave 4: Standardized Workspace Memory Context Loader
        agent_context = None
        try:
            from .context_loader import context_loader
            agent_context = await context_loader.load_context(
                workspace_id=request.workspace_id,
                user_id=getattr(request, "user_id", None),
                rag_context=rag_context,
            )
        except Exception as e:
            logger.warning(f"Context loading failed (non-blocking): {e}")

        plan_dict = {
            "agent_type": request.agent_name,
            "message": request.message,
            "workspace_id": request.workspace_id,
            "rag_context": rag_context,
            "agent_context": agent_context.model_dump() if agent_context and hasattr(agent_context, "model_dump") else (agent_context.__dict__ if agent_context and hasattr(agent_context, "__dict__") else agent_context),
            # Flatten for easy consumption by Act/ReAct
            "context_prompt": _build_context_prompt(rag_context),
        }
        if getattr(request, "execution_plan", None):
            plan_dict["execution_plan"] = (
                request.execution_plan.model_dump()
                if hasattr(request.execution_plan, "model_dump")
                else (
                    request.execution_plan.dict()
                    if hasattr(request.execution_plan, "dict")
                    else request.execution_plan
                )
            )
        return plan_dict


def _build_context_prompt(rag: dict[str, Any]) -> str:
    """Turn RAG bundles into XML fenced context string via ContextAssembler (Documents First, Memories Second)."""
    try:
        from .context.context_assembler import context_assembler
        xml_prompt = context_assembler.assemble_rag_prompt(rag)
        if xml_prompt:
            return xml_prompt
    except Exception:
        pass

    parts: list[str] = []
    # 1. P1 Active Grounding Documents (Authoritative)
    for doc in (rag.get("documents") or [])[:3]:
        doc_text = doc.get("summary", "")[:500]
        chunk = doc.get("chunk_content", "")
        if chunk:
            doc_text += f"\nRelevant excerpt: {chunk[:800]}"
        parts.append(f"Active Document: {doc.get('path')} — {doc_text}")
    # 2. P3 Dynamic Memories (Personalization & Preferences)
    for ent in (rag.get("entities") or [])[:5]:
        parts.append(f"Memory Entity: {ent.get('name')} ({ent.get('type')})")
    for pref in (rag.get("preferences") or [])[:3]:
        parts.append(f"Preference: {pref.get('name')}")
    return "\n".join(parts) if parts else ""


# ── Dynamic ReAct Tool Loop ─────────────────────────────────────

async def _react_approval_gate(
    tool_name: str,
    payload_args: dict[str, Any],
    agent_name: str,
    workspace_id: str,
    user_id: str | None,
    db: Any | None,
    correlation_id: str,
) -> dict[str, Any]:
    """Approval parity for ReAct-selected tools (mirrors static `_dispatch_with_approval`).

    Canonical payload is {"tool": name, "args": cleaned_args}. Execution is
    allowed ONLY after an atomic consume + hash/HMAC verify at this moment
    (`lookup_approval`), so an approval can never become stale authorization.
    Otherwise a PENDING request is created (idempotent-ish: an existing PENDING
    row for the same agent/action is reused) and the loop pauses with its id.
    Returns {"approved": bool, "approval_id": str|None, "error": str|None}.
    Fail-closed: any infrastructure failure refuses execution.
    """
    payload = {"tool": tool_name, "args": payload_args}
    try:
        hit = await lookup_approval(
            workspace_id=workspace_id, agent_name=agent_name, action_type=tool_name,
            payload=payload, consume=True, db=db,
        )
        if hit is not None and hit.get("status") in ("APPROVED", "CONSUMED"):
            logger.info(f"REACT_APPROVAL_CONSUMED correlation={correlation_id} approval={hit.get('id')} tool={tool_name}")
            return {"approved": True, "approval_id": hit.get("id"), "error": None}
    except Exception as _le:
        logger.debug(f"ReAct approval lookup skipped: {_le}")
    # No usable approval: create a PENDING request (reuse an existing one).
    # requested_by is UUID-typed in the ledger: pass the user id only when it
    # parses as UUID, else NULL (fail-open identity here would corrupt the ledger).
    _requested_by: str | None = None
    try:
        import uuid as _uuid
        _requested_by = str(_uuid.UUID(str(user_id))) if user_id else None
    except Exception:
        _requested_by = None
    try:
        from ..database import scoped_session
        from ..services.approval import ApprovalManager
        mgr = ApprovalManager()
        if db is not None:
            try:
                existing = await mgr.list_approvals(db, status="PENDING", workspace_id=workspace_id)
                for item in (existing.items or []):
                    try:
                        if (item.agent_name == agent_name and item.action_type == tool_name
                                and (item.payload or {}) == payload):
                            return {"approved": False, "approval_id": str(item.id), "error": None}
                    except Exception:
                        continue
            except Exception:
                pass
            resp = await mgr.request_approval(
                agent_name, tool_name, payload,
                f"ReAct tool '{tool_name}' requires approval", workspace_id,
                _requested_by, 60, db)
            try:
                await db.commit()
            except Exception:
                with contextlib.suppress(Exception):
                    await db.rollback()
                return {"approved": False, "approval_id": None, "error": "approval store unavailable"}
            return {"approved": False, "approval_id": str(resp.id), "error": None}
        async with scoped_session(workspace_id=workspace_id, require=False) as _sess:
            resp = await mgr.request_approval(
                agent_name, tool_name, payload,
                f"ReAct tool '{tool_name}' requires approval", workspace_id,
                _requested_by, 60, _sess)
            await _sess.commit()
            return {"approved": False, "approval_id": str(resp.id), "error": None}
    except Exception as _ce:
        logger.warning(f"REACT_APPROVAL_REFUSED correlation={correlation_id} tool={tool_name} error={_ce}")
        return {"approved": False, "approval_id": None, "error": str(_ce)[:200]}


async def _try_react_loop(
    agent: BaseAgent,
    message: str,
    workspace_id: str,
    agent_name: str,
    on_token: Any = None,
    context: Any | None = None,
    user_id: str | None = None,
    db: Any | None = None,
    correlation_id: str | None = None,
    request_id: str | None = None,
    state: Any | None = None,
    tenant_id: str | None = None,
    pinned_skill: str | None = None,
    temperature: float | None = None,
    reasoning_effort: str | None = None,
    model: str | None = None,
    provider: str | None = None,
) -> dict[str, Any] | None:
    """Attempt dynamic LLM-driven tool calling with AgentCard prompt and schema contracts.

    Production ReAct mode (opt-in via `agent_react_enabled`): the model proposes
    tools, but every proposal passes the full Muse enforcement ladder —
    existence → arg-schema validation → scope → AgentCard contract → approval
    (lookup-consume or request-and-pause) → budgets → idempotent execution —
    with per-round checkpointing (resume without re-execution), durable
    cancellation, per-round provider failover, and an explicit
    termination_reason on every return. Returns result dict or None to fall
    back to static dispatch (deliberate best-effort ladder, observed).
    """
    import os as _os
    has_llm = bool(
        settings.llm_api_key
        or getattr(settings, "ollama_api_key", None)
        or getattr(settings, "openrouter_api_key", None)
        or getattr(settings, "mistral_api_key", None)
        or getattr(settings, "anthropic_api_key", None)
        or getattr(settings, "gemini_api_key", None)
        or getattr(settings, "openai_api_key", None)
        or getattr(settings, "groq_api_key", None)
        or _os.environ.get("OLLAMA_API_KEY")
        or _os.environ.get("GROQ_API_KEY")
        or _os.environ.get("OPENAI_API_KEY")
        or _os.environ.get("OPENROUTER_API_KEY")
        or _os.environ.get("MISTRAL_API_KEY")
        or _os.environ.get("ANTHROPIC_API_KEY")
        or _os.environ.get("GEMINI_API_KEY")
    )
    if not has_llm and user_id and (provider or db is not None):
        try:
            from ..services.llm_service import llm_service as _chk_llm
            _chk_prov = provider or (getattr(settings, "llm_provider", "") or "").strip().lower()
            if db is not None:
                _res_p, _res_k = await _chk_llm._resolve_api_key(
                    _chk_prov, user_id=user_id, workspace_id=workspace_id, db=db
                )
                has_llm = bool(_res_k and (not provider or _res_p == provider))
            else:
                from ..database import scoped_session
                async with scoped_session(
                    workspace_id=str(workspace_id) if workspace_id else None,
                    tenant_id=tenant_id,
                    user_id=str(user_id),
                ) as _tmp_db:
                    _res_p, _res_k = await _chk_llm._resolve_api_key(
                        _chk_prov, user_id=user_id, workspace_id=workspace_id, db=_tmp_db
                    )
                    has_llm = bool(_res_k and (not provider or _res_p == provider))
        except Exception:
            has_llm = False
    if not _REACT_AVAILABLE or not has_llm:
        return None
    # Only attempt ReAct for agents that could benefit from live tools
    # Skip for very short messages to avoid overhead — still allow via explicit flag
    if len(message.strip()) < 3:
        return None
    import time as _rt

    from .react_policy import (
        ReactRunRecord,
        build_resume_messages,
        check_react_cancel,
        compact_messages,
        estimate_tokens,
        record_react_run,
        redact_secrets,
    )
    _react_start = _rt.monotonic()
    run_id = request_id or __import__("uuid").uuid4().hex[:12]
    corr = correlation_id or run_id
    # Tenant binding: explicit param wins, middleware context is authoritative.
    _tenant = tenant_id
    if not _tenant:
        try:
            from ..middleware.tenant import TenantContext as _TC
            _tenant = _TC.get_tenant_id()
        except Exception:
            _tenant = None
    _run_budgets: dict[str, float] = {}
    with contextlib.suppress(Exception):
        _run_budgets = dict(getattr(state, "budgets", None) or {})
    if not _run_budgets:
        try:
            from .state import DEFAULT_RUN_BUDGETS as _DRB
            _run_budgets = dict(_DRB)
        except Exception:
            _run_budgets = {"max_iterations": 3, "max_tool_calls": 12, "max_tokens": 12000,
                            "max_cost_usd": 0.50, "max_duration_s": 120.0}
    _deadline = _react_start + float(_run_budgets.get("max_duration_s", 120.0))
    _max_tools = int(_run_budgets.get("max_tool_calls", 12))
    _max_tokens = int(_run_budgets.get("max_tokens", 12000))
    _rec = ReactRunRecord(correlation_id=corr, run_id=str(run_id), agent_name=agent_name,
                          workspace_id=str(workspace_id), tenant_id=_tenant)
    _seen_tool_calls: list[dict[str, Any]] = []
    _round_records: list[dict[str, Any]] = []
    # Defined up-front so exception paths (before the compiler block) can
    # still build honest terminal cards.
    prompt_manifest: dict[str, Any] = {"compiler": "prompt_compiler/v1", "compiled": False}
    try:
        _rec.model_name = model or getattr(settings, "llm_model", "")
        _rec.model_provider = provider or getattr(settings, "llm_provider", "")
    except Exception:
        pass

    async def _finish(termination: str, card: dict[str, Any] | None,
                      snapshot_status: str = "terminal") -> dict[str, Any] | None:
        """Attach termination + react metadata, checkpoint terminal status, record."""
        from .react_policy import REACT_TERMINATION_MAP
        _rec.termination = termination
        _rec.duration_ms = (_rt.monotonic() - _react_start) * 1000
        with contextlib.suppress(Exception):
            record_react_run(_rec)
        if card is not None:
            try:
                card["termination_reason"] = REACT_TERMINATION_MAP.get(termination, termination)
                _react_meta = card.get("react") if isinstance(card.get("react"), dict) else {}
                _react_meta.update({"run_id": str(run_id), "rounds": _rec.rounds,
                                    "tool_calls": _rec.tool_calls, "termination": termination,
                                    "resumed": _rec.resumed,
                                    "provider_fallbacks": _rec.provider_fallbacks})
                card["react"] = _react_meta
                # Outer-loop budget/cycle accounting: expose provider tool_calls
                # so LoopSafetyTracker + SSE tool_start events see ReAct work.
                try:
                    if "tool_calls" not in card and _seen_tool_calls:
                        card["tool_calls"] = list(_seen_tool_calls)
                    if "tool_observations" not in card and _round_records:
                        card["tool_observations"] = [r.get("observation") for r in _round_records if r.get("observation")]
                except Exception:
                    pass
            except Exception:
                pass
        # Checkpoint even on ladder-fallthrough (card None): the rounds ledger
        # stays observable and resumable; returning None claims nothing.
        if state is not None and request_id:
            try:
                _rounds = []
                try:
                    _snap = (getattr(state, "phases", {}) or {}).get(f"react_run_{request_id}") or {}
                    _rounds = _snap.get("rounds") or []
                except Exception:
                    pass
                state.add_phase(f"react_run_{request_id}",
                                {"status": snapshot_status, "termination": termination,
                                 "rounds": _rounds, "run_id": str(run_id)})
                await _save_react_checkpoint(state)
            except Exception as _cke:
                logger.debug(f"ReAct terminal checkpoint skipped: {_cke}")
        await _broadcast_ws(workspace_id, "AGENT_COMPLETE", {
            "agent": agent_name,
            "run_id": str(run_id),
            "termination": termination,
            "card": card,
        })
        return card

    async def _save_react_checkpoint(_st: Any) -> None:
        try:
            await save_checkpoint(_st)
        except Exception as _ce:
            logger.warning(f"ReAct checkpoint save failed (run continues in-memory): {_ce}")

    async def _terminal_card(summary: str, reason: str, action: str = "error",
                       confidence: float = 0.0, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        _card: dict[str, Any] = {
            "agent_name": agent_name,
            "action": action,
            "confidence": confidence,
            "result": {"summary": summary, "details": None, "proposals": [], "questions": []},
            "prompt_manifest": prompt_manifest,
        }
        # Budget/timeout terminations propagate the ceiling marker so the OUTER
        # run loop terminates with the truthful reason (never no_progress).
        try:
            from .react_policy import REACT_TERMINATION_MAP
            _mapped = REACT_TERMINATION_MAP.get(reason, reason)
            if _mapped in ("cost_budget", "policy_stop", "timeout", "tool_budget", "token_budget"):
                _card["result"]["_ceiling"] = _mapped
        except Exception:
            pass
        if extra:
            _card.update(extra)
        return await _finish(reason, _card)

    try:
        import json

        from ..services.llm_service import llm_service
        from .card_registry import get_agent_card

        # Retrieve declarative AgentCard for prompt templating & schema verification
        card = getattr(agent, "card", None) or get_agent_card(agent_name)
        card_tools = set(card.tools) if (card and getattr(card, "tools", None)) else set()
        agent_tools = {t.name for t in getattr(agent, "tools", []) or []}

        # Build tool schemas — dynamic least-privilege discovery via ToolRegistryService
        try:
            from ..services.tool_registry_service import tool_registry_service
            ordered = await tool_registry_service.discover_tools(
                agent_name=agent_name,
                workspace_id=str(workspace_id) if workspace_id else None,
                tenant_id=str(_tenant) if _tenant else None,
                card=card,
                declared_tools=agent_tools | card_tools,
            )
        except Exception:
            declared = agent_tools | card_tools
            ordered = [td for td in ALL_TOOLS.values() if td.name in declared]

        ordered = ordered[:48]
        if not ordered:
            return None

        # System 1: Fast routing candidate prioritization via Jev (<50ms)
        try:
            from ..services.jev_service import jev_service
            _tool_choices = [td.name for td in ordered]
            if len(_tool_choices) > 6:
                _top_choice = await jev_service.choice(message, _tool_choices)
                if _top_choice in _tool_choices:
                    ordered.sort(key=lambda td: 0 if td.name == _top_choice else 1)
        except Exception as _je:
            logger.debug(f"Jev routing candidate selection skipped: {_je}")

        ordered = ordered[:32]
        agent_allowed_scopes = [td.required_scope for td in ordered]
        tool_schemas = [
            {"type": "function", "function": {"name": td.name, "description": td.description, "parameters": td.input_schema}}
            for td in ordered
        ]

        # Render structured system prompt with safety boundaries, profile, and contracts
        # Check dynamic DB prompt registry first for versioned / tenant prompt (R-05)
        prompt_entry = None
        try:
            from ..services.prompt_registry import prompt_registry
            prompt_entry = prompt_registry.get_prompt(
                agent_name,
                workspace_id=str(workspace_id) if workspace_id else None,
            )
        except Exception as _pr_err:
            logger.debug(f"Prompt registry lookup skipped: {_pr_err}")

        if prompt_entry and getattr(prompt_entry, "template", None):
            system_content = prompt_entry.template
        elif hasattr(agent, "get_system_prompt"):
            system_content = agent.get_system_prompt(context=context)
        elif card and hasattr(card, "render_system_prompt"):
            system_content = card.render_system_prompt(context=context)
        else:
            system_content = (getattr(agent, "mission", "") or f"You are the {agent_name} agent.").strip()
            system_content += " You have access to tools. Call them when they help answer the user's request. After tool results, synthesise a helpful answer."

        # ---------------------------------------------------------------------
        # Skill injection — the single prompt seam.
        #
        # The directive goes into PromptLayers.workspace_skills, an UNTRUSTED
        # layer, NOT into system_content. A skill document is workspace-authored:
        # any workspace member can write one, so splicing it into system_content
        # put tenant-supplied text inside the never-truncated trusted block
        # (`agent_contract`) where it would read as platform policy. The
        # compiled path is what actually produces the messages, so the layer is
        # where it has to land to be fenced, budgeted and recorded at all.
        #
        # `build_skill_directive` returns text="" when nothing is injectable, so
        # the no-op case is byte-identical (covered by
        # test_loop_system_content_is_byte_identical_when_no_skill_is_injectable
        # and test_skill_prompt_layer's golden-compile test).
        #
        # Guarded deliberately:
        #   - no `workspace_id` means no lookup at all (test asserts no
        #     scoped_session is opened in that case);
        #   - any failure is swallowed, because a skills lookup must never take
        #     down an agent run or degrade the prompt it would have augmented.
        #
        # F-0: the lookup runs on a short-lived `scoped_session` bound to the
        # request identity, NOT on the caller's `db`. Both real route shapes
        # pass a session that cannot answer this read — the buffered chat route
        # passes `db=None` outright, and the stream route's session has already
        # committed, so on PostgreSQL the RLS GUCs are gone and the query
        # returns zero rows while raising nothing. That made skills silently
        # never apply on real routes. `scoped_session` is the repository's
        # established pattern for exactly this read (see database.py; tools
        # executor uses `require=False` on request paths the same way), and the
        # database still fails closed on a missing scope.
        # The lookup runs through `_skill_directive_if_present`, the single
        # seam shared with the static dispatch fallback below — see there for
        # scope/skip/swallow details.
        _skill_text, _skill_injected = await _skill_directive_if_present(
            workspace_id,
            tenant_id=_tenant,
            user_id=user_id,
            agent_name=agent_name,
            allowed_scopes=agent_allowed_scopes,
            user_message=message,
            pinned_skill=pinned_skill,
            usage_run_id=request_id,
        )

        # (messages are built after the prompt manifest so resume-replay can
        # reuse the exact same system/user content — see below.)

        # Phase B §9: PromptCompiler manifest for provenance. The compiler runs
        # over the same parts (trusted system + quarantined untrusted context)
        # and its manifest — prompt_id/version, layers, budget, content hash,
        # injection flag — is attached to results. Message content is unchanged
        # (no behavior change); the manifest makes construction deterministic
        # enough for replay/provenance.
        _compiled_messages = None
        try:
            from ..services.prompt_compiler import PromptCompiler, PromptLayers
            _tool_desc = "\n".join(f"- {td.name}: {td.description}" for td in ordered[:32])
            clean_user_message = message
            rag_evidence = ""
            if "\n\n[Context from knowledge graph" in message:
                parts = message.split("\n\n[Context from knowledge graph", 1)
                clean_user_message = parts[0].strip()
                rag_evidence = "[Context from knowledge graph" + parts[1]

            _layers = PromptLayers(
                platform_policy="Vaeloom agent runtime: least-privilege tools, approval gates, workspace isolation.",
                safety_policy="\n".join(getattr(card, "safety_guidelines", []) or []) if card else "",
                agent_contract=system_content or getattr(card, "description", "") or getattr(agent, "mission", ""),
                task_contract=f"Handle request: {clean_user_message[:500]}",
                user_intent=clean_user_message[:2000],
                # This ReAct helper has neither `rag_context` nor `plan` in
                # scope — recalled memory is injected by `_act_phase_inner`,
                # which embeds it into the message this function parses at
                # "[Context from knowledge graph" below.
                memory_context="",
                evidence=rag_evidence[:3000],
                tool_context=_tool_desc,
                observations="",
                workspace_skills=_skill_text,
                current_state="",
                output_contract=json.dumps(getattr(card, "output_schema", {}) or {})[:2000] if card else "",
            )
            _compiled = PromptCompiler().compile(
                _layers, agent_name=agent_name,
                agent_version=getattr(card, "version", "v1.0") if card else "v1.0",
                task_type=agent_name,
                untrusted_sources={
                    "tool_context": "tool-registry",
                    "evidence": "rag_context",
                    "workspace_skills": "workspace:skills",
                },
            )
            prompt_manifest = {**_compiled.manifest, "compiled": True}
            if _compiled.messages:
                _compiled_messages = _compiled.messages
        except Exception as _pc_exc:
            logger.debug(f"PromptCompiler manifest skipped: {_pc_exc}")

        # Loop budget: workspace capability → agent card → global setting → 5.
        # The resolver also reports WHICH layer decided, and the previous
        # expression is kept as the failure path so a config lookup can never
        # take down a run. The import is function-local for the same reason as
        # the skill-injection import above: read at call time, so a test
        # patching the module attribute actually intercepts it.
        try:
            from ..services.capability_runtime_config import resolve_agent_max_rounds

            max_rounds, _rounds_source = await resolve_agent_max_rounds(
                db, workspace_id, agent_name, card=card
            )
            # INFO, not DEBUG: "why did my agent stop at 3 rounds" is a support
            # question, and the source string is the only answer. One line per
            # run is cheap against the per-round logging below it.
            logger.info(
                f"REACT_ROUNDS agent={agent_name} workspace={workspace_id} "
                f"rounds={max_rounds} source={_rounds_source}"
            )
        except Exception as _rc_exc:
            card_max = getattr(card, "max_react_rounds", None) if card else None
            max_rounds = max(
                1, int(card_max or getattr(settings, "agent_max_react_rounds", 5) or 5)
            )
            logger.debug(f"ReAct round budget resolution fell back to card/setting: {_rc_exc}")

        # Resume-from-checkpoint (§17): replay fully-recorded rounds WITHOUT
        # re-executing tools. A crashed run continues; completed side effects
        # are never replayed (executor durable idempotency is the second net).
        messages: list[dict[str, Any]] = _compiled_messages if _compiled_messages else [
            {"role": "system", "content": system_content},
            {"role": "user", "content": message},
        ]
        _replayed_fps: list[str] = []
        if state is not None and request_id:
            try:
                _replayed, _done = build_resume_messages(
                    getattr(state, "phases", {}) or {}, request_id, system_content, message)
                if _replayed is not None:
                    messages = _replayed
                    _rec.resumed = True
                    for _rm in _replayed[2:]:
                        if isinstance(_rm, dict) and _rm.get("role") == "assistant":
                            for _rtc in (_rm.get("tool_calls") or []):
                                _fn = ((_rtc.get("function") or {}).get("name", ""))
                                _ag = ((_rtc.get("function") or {}).get("arguments", {}))
                                try:
                                    from .loop_safety import tool_fingerprint as _tfp
                                    _replayed_fps.append(_tfp(_fn, _ag if isinstance(_ag, dict) else {}))
                                except Exception:
                                    pass
                    _rec.tool_calls = len(_replayed_fps)
                    logger.info(f"REACT_RESUME correlation={corr} run={run_id} replayed={len(_replayed_fps)} rounds (no re-execution)")
            except Exception as _re:
                logger.debug(f"ReAct resume skipped: {_re}")

        # Inner-run safety tracker: repeat/cycle + budget detection scoped to
        # this ReAct execution (the outer loop tracks outer iterations only).
        from .loop_safety import LoopSafetyTracker
        _tracker = LoopSafetyTracker(
            max_iterations=max_rounds,
            max_tool_calls=_max_tools,
            max_tokens=_max_tokens,
            max_cost_usd=float(_run_budgets.get("max_cost_usd", 0.50)),
            max_duration_s=float(_run_budgets.get("max_duration_s", 120.0)),
        )
        try:
            for _fp in _replayed_fps:
                _tracker.tool_fingerprints.append(_fp)
                _tracker.tool_calls += 1
        except Exception:
            pass
        _consecutive_denials = 0
        _tokens_est = 0
        with contextlib.suppress(Exception):
            _tokens_est = estimate_tokens(system_content + message)

        for _round in range(max_rounds):
            # ── Durable cancellation first: no new side effects after cancel.
            if await check_react_cancel(request_id):
                logger.info(f"REACT_CANCELLED correlation={corr} run={run_id} round={_round}")
                return await _terminal_card("ReAct run cancelled by user request.", "cancelled")
            _rec.rounds += 1
            await _broadcast_ws(workspace_id, "AGENT_STEP", {
                "agent": agent_name,
                "round": _round,
                "run_id": str(run_id),
                "status": "thinking",
            })
            # ── Wall-clock / tool-call / token budgets (deterministic stops).
            if _rt.monotonic() >= _deadline:
                return await _terminal_card(f"ReAct run exceeded wall-clock budget ({_run_budgets.get('max_duration_s')}s).", "budget_time")
            if _rec.tool_calls >= _max_tools:
                return await _terminal_card(f"ReAct run exceeded tool-call budget ({_max_tools}).", "budget_tools")
            if _tokens_est >= _max_tokens:
                return await _terminal_card(f"ReAct run exceeded token budget ({_max_tokens}).", "budget_tokens")
            # ── Repeat/cycle detection: the model must never loop forever.
            try:
                if _tracker.detect_cycle() == "cycle_detected":
                    return await _terminal_card("ReAct run stopped: repeated action cycle detected with no progress.", "cycle")
            except Exception:
                pass
            # Per-round spend re-check: every round burns an LLM call. On
            # exhaustion return the card directly (NOT None) so we don't fall
            # through to static dispatch and spend more. Round 0 already passed
            # the act-phase gate.
            if _round > 0:
                ceiling_msg, ceiling_kind = await _check_spend_and_quota(workspace_id, agent_name)
                if ceiling_msg:
                    return await _terminal_card(ceiling_msg, ceiling_kind)
            # Context bound: compact history before every provider call.
            try:
                messages, _compacted = compact_messages(messages)
                if _compacted:
                    _rec.compacted = True
            except Exception:
                pass
            # Streaming round — real text deltas forwarded via on_token as they arrive
            content_str = ""
            tool_calls: list[dict[str, Any]] = []
            _round_model = _rec.model_name
            _round_provider = _rec.model_provider
            # These referenced a bare `request` object that does not exist in
            # this scope, so every ReAct round raised NameError, the outer
            # handler swallowed it into a None return, and the entire ReAct loop
            # was a no-op. `_rec.model_name` already falls back to
            # settings.llm_model (see _rec setup above).
            _req_model = _rec.model_name or getattr(settings, "llm_model", None)
            _req_provider = provider or None
            _req_temp = temperature if temperature is not None else (getattr(settings, "llm_temperature", 0.7) or 0.7)
            _req_effort = reasoning_effort
            try:
                async for evt in llm_service.generate_completion_with_tools_stream(
                    messages=messages, tools=tool_schemas,
                    model=_req_model,
                    temperature=_req_temp,
                    provider_override=_req_provider,
                    user_id=user_id, workspace_id=workspace_id, db=db,
                    correlation_id=corr,
                    reasoning_effort=_req_effort,
                ):
                    etype = evt.get("type")
                    if etype == "text_delta":
                        delta = evt.get("text", "")
                        content_str += delta
                        if on_token and delta:
                            with contextlib.suppress(Exception):
                                on_token(delta)
                    elif etype == "tool_calls":
                        tool_calls = evt.get("tool_calls") or []
                    elif etype == "done":
                        pass
            except Exception as e:
                # Per-round provider failover (§18): the stream path is
                # single-attempt by design (a mid-stream hop would corrupt
                # tokens). On RETRYABLE provider failures, take exactly one
                # buffered round through generate_completion_with_tools — the
                # completed cross-provider fallback chain — and continue the
                # loop. Terminal failures fall through to static (None).
                _fell_back = False
                try:
                    from ..services.llm_service import _classify_exc
                    _pol = _classify_exc(e)
                    _rec.failure_category = _pol.get("category")
                    logger.warning(f"ReAct LLM stream failed (round {_round}): {e} category={_pol.get('category')} terminal={_pol.get('terminal')}")
                    if not _pol.get("terminal"):
                        from ..services.llm_service import llm_service as _fb_llm
                        _fb = await _fb_llm.generate_completion_with_tools(
                            messages=messages, tools=tool_schemas,
                            model=_req_model,
                            temperature=_req_temp,
                            provider_override=_req_provider,
                            user_id=user_id, workspace_id=workspace_id, db=db,
                            correlation_id=corr,
                            reasoning_effort=_req_effort,
                        )
                        _fell_back = True
                        _rec.provider_fallbacks += 1
                        # The downgrade is otherwise invisible: the hop happens
                        # inside a bare except and the only prior line reports the
                        # failure, not the fact that a different provider
                        # answered. Log the hop with the run correlation so a
                        # fallback can be attributed to the run that caused it
                        # and not mistaken for a first-try success.
                        logger.warning(
                            "LLM provider downgraded mid-round; completed via "
                            "cross-provider fallback chain (correlation_id=%s)",
                            corr,
                        )
                        _round_model = str(_fb.get("model") or _round_model)
                        try:
                            from ..services.llm_service import _infer_provider_from_model as _ipm
                            _round_provider = _ipm(_round_model)
                        except Exception:
                            pass
                        _fb_content = _fb.get("content", "")
                        if isinstance(_fb_content, list):
                            content_str = " ".join(b.get("text", "") for b in _fb_content if isinstance(b, dict))
                        else:
                            content_str = str(_fb_content or "")
                        tool_calls = _fb.get("tool_calls") or []
                except Exception as _fbe:
                    import sys as _sysf
                    import traceback as _tbf
                    print("DBG fallback-round traceback: " + "".join(_tbf.format_exception(_fbe))[-2500:],
                          file=_sysf.stderr, flush=True)
                    logger.warning(f"ReAct fallback round failed: {_fbe}")
                if not _fell_back and not tool_calls and not content_str.strip():
                    await _finish("provider_down", None)
                    return None
                # If the buffered round produced tool calls, fall through to
                # the tool-execution section below with them.

            # Token estimate for the run budget (streams carry no usage block).
            with contextlib.suppress(Exception):
                _tokens_est += estimate_tokens(content_str)

            # Deadline re-check after wake: the streaming LLM call above
            # contains its own retry/backoff sleeps (429 backoff + tenacity
            # retries in llm_service) that can push the run past the
            # wall-clock budget. Never execute new tool side effects after
            # the deadline — stop with the truthful timeout reason.
            if _rt.monotonic() >= _deadline:
                return await _terminal_card("ReAct run exceeded wall-clock budget.", "budget_time")

            # No tool calls → LLM produced direct answer
            if not tool_calls:
                if content_str.strip():
                    parsed_json = None
                    cleaned = content_str.strip()
                    if cleaned.startswith("```json"):
                        cleaned = cleaned[7:]
                        if cleaned.endswith("```"):
                            cleaned = cleaned[:-3]
                        cleaned = cleaned.strip()
                    elif cleaned.startswith("```"):
                        cleaned = cleaned[3:]
                        if cleaned.endswith("```"):
                            cleaned = cleaned[:-3]
                        cleaned = cleaned.strip()

                    if cleaned.startswith("{") and cleaned.endswith("}"):
                        try:
                            parsed_json = json.loads(cleaned)
                        except Exception:
                            parsed_json = None

                    if parsed_json and isinstance(parsed_json, dict):
                        # Structured-output gate (Phase B §11): validation controls
                        # flow. Invalid output gets one repair round with the
                        # errors fed back; persistent failure is an explicit
                        # validation failure, never a silent success.
                        _ok, _errs = True, []
                        try:
                            if hasattr(agent, "validate_output"):
                                _ok, _errs = agent.validate_output(parsed_json)
                            elif card and hasattr(card, "validate_output"):
                                _ok, _errs = card.validate_output(parsed_json)
                        except Exception as _ve:
                            _ok, _errs = False, [str(_ve)]
                        if not _ok:
                            logger.warning(f"ReAct: structured validation failed for {agent_name}: {_errs} — repair round")
                            messages.append({"role": "assistant", "content": content_str or None, "tool_calls": []})
                            messages.append({"role": "user", "content": (
                                "Your previous response failed output validation with these errors:\n"
                                + "\n".join(f"- {e}" for e in _errs[:5])
                                + "\nRespond with corrected JSON matching the output contract."
                            )})
                            try:
                                from ..services.llm_service import llm_service as _repair_llm
                                _repair = await _repair_llm.generate_completion(
                                    messages=messages, temperature=0.0, max_tokens=800,
                                    user_id=user_id, workspace_id=workspace_id, db=db,
                                    correlation_id=correlation_id,
                                )
                                _repaired = (_repair.get("content") or "").strip()
                                if _repaired.startswith("{") and _repaired.endswith("}"):
                                    try:
                                        parsed_json = json.loads(_repaired)
                                    except Exception:
                                        pass
                                    else:
                                        try:
                                            if hasattr(agent, "validate_output"):
                                                _ok, _errs = agent.validate_output(parsed_json)
                                            elif card and hasattr(card, "validate_output"):
                                                _ok, _errs = card.validate_output(parsed_json)
                                        except Exception as _ve2:
                                            _ok, _errs = False, [str(_ve2)]
                            except Exception as _re:
                                logger.warning(f"ReAct: validation repair call failed: {_re}")
                            if not _ok:
                                return await _terminal_card(
                                    "Response validation failed — output did not match the agent contract.",
                                    "validation_failed",
                                    extra={"validation_errors": _errs[:10]},
                                )

                        if "summary" in parsed_json or "proposals" in parsed_json:
                            return await _finish("answered_structured", {
                                "agent_name": agent_name,
                                "action": parsed_json.get("action", getattr(card, "autonomy", "suggest") if card else "suggest"),
                                "confidence": 0.92,
                                "result": parsed_json if "summary" in parsed_json else {
                                    "summary": parsed_json.get("summary", content_str[:800]),
                                    "details": parsed_json.get("details", content_str),
                                    "proposals": parsed_json.get("proposals", []),
                                    "questions": parsed_json.get("questions", []),
                                },
                                "prompt_manifest": prompt_manifest,
                            })

                    return await _finish("answered", {
                        "agent_name": agent_name,
                        "action": getattr(card, "autonomy", "suggest") if card else "suggest",
                        "confidence": 0.88,
                        "result": {"summary": content_str[:800], "details": content_str, "proposals": [], "questions": []},
                        "prompt_manifest": prompt_manifest,
                    })
                await _finish("failure", None)
                return None

            # Execute each tool call sequentially (preserving order) through the
            # full enforcement ladder. Model proposals are untrusted input.
            from .loop_safety import tool_fingerprint as _tool_fp
            from .react_policy import (
                REACT_CHECKPOINT_OBS_CHARS as _OBS_CAP,
            )
            from .react_policy import (
                validate_tool_arguments as _validate_args,
            )

            async def _snapshot_running() -> None:
                if state is None or not request_id:
                    return
                try:
                    state.add_phase(f"react_run_{request_id}",
                                    {"status": "running", "run_id": str(run_id),
                                     "agent": agent_name, "rounds": list(_round_records)})
                    await _save_react_checkpoint(state)
                except Exception as _se:
                    logger.debug(f"ReAct running checkpoint skipped: {_se}")

            def _record_round(
                tname: str,
                tc_id: str,
                fp: str,
                args_red: Any,
                status: str,
                observation: str,
                assistant_text: str,
                model: str = _round_model,
                provider: str = _round_provider,
            ) -> None:
                try:
                    _obs = str(observation or "")
                    if len(_obs) > _OBS_CAP:
                        _obs = _obs[:_OBS_CAP] + " …[checkpoint-truncated]"
                    _obs_red, _ = redact_secrets(_obs)
                    try:
                        _args_blob = json.dumps(args_red, default=str)
                        _args_stored: Any = args_red if len(_args_blob) <= 2000 else {"_truncated": True, "fp": fp}
                    except Exception:
                        _args_stored = {"_truncated": True, "fp": fp}
                    _asst = str(assistant_text or "")
                    if len(_asst) > 2000:
                        _asst = _asst[:2000] + " …[checkpoint-truncated]"
                    _asst_red, _ = redact_secrets(_asst)
                    _round_records.append({
                        "tool": tname, "tool_call_id": tc_id, "args_fp": fp,
                        "args_redacted": _args_stored, "result_status": status,
                        "observation": _obs_red if isinstance(_obs_red, str) else str(_obs_red),
                        "assistant_text": _asst_red if isinstance(_asst_red, str) else str(_asst_red),
                        "model": model, "provider": provider,
                        "at": __import__("datetime").datetime.now(__import__("datetime").UTC).isoformat(),
                    })
                except Exception as _rre:
                    logger.debug(f"ReAct round record skipped: {_rre}")

            def _is_tool_read_only(tname: str, td: Any | None) -> bool:
                if not td:
                    return False
                try:
                    from ..tools.executor import approval_gated_tools
                    if tname in approval_gated_tools():
                        return False
                except Exception:
                    pass
                cat = getattr(td, "category", "") or ""
                scope = getattr(td, "required_scope", "") or ""
                return (
                    cat in ("memory_read", "connector_read")
                    or scope.endswith(".read")
                    or getattr(td, "read_only", False) is True
                )

            # EV-11: Batch read-only tools for concurrent execution via asyncio.gather
            _batches: list[list[dict[str, Any]]] = []
            _curr_ro: list[dict[str, Any]] = []
            for _tc in tool_calls:
                _fn = (_tc.get("function") or {}).get("name", "")
                try:
                    from ..tools.executor import get_tool_definition as _get_td_chk
                    _td_chk = _get_td_chk(_fn)
                except Exception:
                    _td_chk = ALL_TOOLS.get(_fn)
                if _is_tool_read_only(_fn, _td_chk):
                    _curr_ro.append(_tc)
                else:
                    if _curr_ro:
                        _batches.append(_curr_ro)
                        _curr_ro = []
                    _batches.append([_tc])
            if _curr_ro:
                _batches.append(_curr_ro)

            for _batch in _batches:
                if len(_batch) > 1:
                    # Parallel execution of read-only tools
                    async def _exec_one_ro(tc_item: dict[str, Any]):
                        if await check_react_cancel(request_id):
                            return {"_cancelled": True}
                        if _rt.monotonic() >= _deadline:
                            return {"_deadline": True}
                        if _rec.tool_calls >= _max_tools:
                            return {"_budget": True}
                        _f = tc_item.get("function", {}) or {}
                        _tn = _f.get("name", "")
                        _tcid = tc_item.get("id", _tn) or _tn
                        _a = _f.get("arguments", {})
                        if isinstance(_a, str):
                            try:
                                _a = json.loads(_a)
                            except Exception:
                                _a = {}
                        if not isinstance(_a, dict):
                            _a = {}
                        try:
                            from ..tools.executor import get_tool_definition as _gtd
                            _td = _gtd(_tn)
                        except Exception:
                            _td = ALL_TOOLS.get(_tn)
                        if not _td:
                            return {"tc": tc_item, "tname": _tn, "tc_id": _tcid, "args": _a, "td": None,
                                    "result": {"status": "error", "tool": _tn, "result": f"Unknown tool '{_tn}' — not in available tool list"}}
                        _ok, _clean, _errs = _validate_args(_td, _a, workspace_id=str(workspace_id), tenant_id=_tenant, user_id=user_id)
                        if not _ok:
                            return {"tc": tc_item, "tname": _tn, "tc_id": _tcid, "args": _a, "td": _td,
                                    "result": {"status": "error", "tool": _tn, "result": f"Invalid arguments: {'; '.join(_errs[:4])}"}}
                        _a = _clean
                        from ..tools.executor import check_permission
                        if not await check_permission(agent_allowed_scopes, _td.required_scope):
                            return {"tc": tc_item, "tname": _tn, "tc_id": _tcid, "args": _a, "td": _td,
                                    "result": {"status": "error", "tool": _tn, "result": f"Permission denied: scope {_td.required_scope} not allowed for agent {agent_name}"}}
                        await _broadcast_ws(workspace_id, "AGENT_TOOL_EXECUTION", {
                            "agent": agent_name,
                            "run_id": str(run_id),
                            "tool": _tn,
                            "args": _a,
                            "status": "executing",
                        })
                        try:
                            _res = await _exec_tool(_td, _a, agent_id=agent_name, agent_scopes=agent_allowed_scopes, workspace_id=workspace_id)
                        except Exception as _e:
                            from .react_policy import classify_tool_failure as _ctf
                            _cls, _why = _ctf(_e)
                            _res = {"status": "error", "tool": _tn, "result": str(_e)[:2000], "failure_class": _cls}
                        await _broadcast_ws(workspace_id, "AGENT_TOOL_EXECUTION", {
                            "agent": agent_name,
                            "run_id": str(run_id),
                            "tool": _tn,
                            "status": _res.get("status", "error"),
                            "result_summary": str(_res.get("result", ""))[:200],
                        })
                        return {"tc": tc_item, "tname": _tn, "tc_id": _tcid, "args": _a, "td": _td, "result": _res}

                    _ro_results = await asyncio.gather(*[_exec_one_ro(_tc) for _tc in _batch])
                    for _out in _ro_results:
                        if _out.get("_cancelled"):
                            logger.info(f"REACT_CANCELLED correlation={corr} run={run_id} during-tools")
                            return await _terminal_card("ReAct run cancelled by user request.", "cancelled")
                        if _out.get("_deadline"):
                            return await _terminal_card("ReAct run exceeded wall-clock budget.", "budget_time")
                        if _out.get("_budget"):
                            return await _terminal_card(f"ReAct run exceeded tool-call budget ({_max_tools}).", "budget_tools")
                        _tc = _out["tc"]
                        tname = _out["tname"]
                        tc_id = _out["tc_id"]
                        args = _out["args"]
                        td = _out["td"]
                        result = _out["result"]
                        with contextlib.suppress(Exception):
                            _seen_tool_calls.append({"id": tc_id, "type": "function", "function": {"name": tname, "arguments": args}})
                        _status = str(result.get("status", "error"))
                        try:
                            _fp2 = _tool_fp(tname, args)
                            _tracker.tool_fingerprints.append(_fp2)
                            _tracker.tool_calls += 1
                            _rec.tool_calls += 1
                            with contextlib.suppress(Exception):
                                _tokens_est += estimate_tokens(json.dumps(result, default=str)[:8000])
                            if _status != "success":
                                _rec.tool_failures += 1
                            else:
                                _consecutive_denials = 0
                            if _status == "error" and ("denied" in str(result.get("result", "")).lower() or "not allowed" in str(result.get("result", "")).lower()):
                                _consecutive_denials += 1
                            if state is not None:
                                with contextlib.suppress(Exception):
                                    state.record_tool_call(tname, _fp2, _status)
                        except Exception:
                            _fp2 = ""
                        if _consecutive_denials >= 3:
                            if state is not None:
                                with contextlib.suppress(Exception):
                                    state.record_policy("react_policy_stop", f"{tname} denied x3")
                            return await _terminal_card(f"ReAct run stopped: tool '{tname}' repeatedly denied by policy.", "policy_denied")
                        try:
                            from ..utils.sanitize import (
                                looks_like_prompt_injection,
                                sanitize_tool_output,
                            )
                            raw_tool_str = json.dumps(result)
                            if looks_like_prompt_injection(raw_tool_str):
                                logger.warning(f"ReAct: tool '{tname}' output flagged as potential prompt injection — sanitizing")
                            sanitized_content = sanitize_tool_output(raw_tool_str, tool_name=tname)
                        except Exception:
                            sanitized_content = json.dumps(result)[:4000]
                        try:
                            from ..services.prompt_compiler import quarantine
                            quarantined_tool_output, _ = quarantine(sanitized_content, source=f"tool:{tname}")
                        except Exception:
                            quarantined_tool_output = f"<untrusted-data source=\"tool:{tname}\">\n{sanitized_content}\n</untrusted-data>"
                        messages.append({"role": "assistant", "content": content_str or None, "tool_calls": [_tc]})
                        messages.append({"role": "tool", "tool_call_id": tc_id, "content": quarantined_tool_output})
                        try:
                            if state is not None:
                                with contextlib.suppress(Exception):
                                    state.record_observation(quarantined_tool_output)
                            _record_round(tname, tc_id, _fp2, args, _status, quarantined_tool_output, content_str)
                            await _snapshot_running()
                        except Exception:
                            pass
                    continue

                tc = _batch[0]
                # Durable cancellation before every consequential step.
                if await check_react_cancel(request_id):
                    logger.info(f"REACT_CANCELLED correlation={corr} run={run_id} during-tools")
                    return await _terminal_card("ReAct run cancelled by user request.", "cancelled")
                if _rt.monotonic() >= _deadline:
                    return await _terminal_card("ReAct run exceeded wall-clock budget.", "budget_time")
                if _rec.tool_calls >= _max_tools:
                    return await _terminal_card(f"ReAct run exceeded tool-call budget ({_max_tools}).", "budget_tools")
                func = tc.get("function", {}) or {}
                tname = func.get("name", "")
                tc_id = tc.get("id", tname) or tname
                args = func.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                if not isinstance(args, dict):
                    args = {}
                # SSE/budget honesty: _seen_tool_calls feeds outer-budget
                # accounting + SSE tool_start events, so entries are appended
                # ONLY when execution is actually attempted below (denied /
                # unknown / rejected / paused proposals never "started").
                # The checkpoint ledger records every proposal regardless.
                # Merged lookup: static ALL_TOOLS ∪ dynamic MCP — fixes bug where mcp__* tools
                # were offered in tool_schemas but missed here (were incorrectly skipped).
                try:
                    from ..tools.executor import get_tool_definition as _get_td
                    td = _get_td(tname)
                except Exception:
                    td = ALL_TOOLS.get(tname)
                if not td:
                    logger.warning(f"ReAct: unknown tool '{tname}' requested by LLM — skipping")
                    # Feed back an error so LLM can self-correct in next round
                    messages.append({"role": "assistant", "content": content_str or None, "tool_calls": [tc]})
                    messages.append({"role": "tool", "tool_call_id": tc_id, "content": json.dumps({"status": "error", "tool": tname, "result": f"Unknown tool '{tname}' — not in available tool list"})[:4000]})
                    try:
                        _fp0 = _tool_fp(tname, {})
                        _tracker.tool_fingerprints.append(_fp0)
                        _record_round(tname, tc_id, _fp0, {}, "unknown_tool",
                                      f"Unknown tool '{tname}' — not in available tool list", content_str)
                        await _snapshot_running()
                    except Exception:
                        pass
                    # Hallucination-rate early stop: repeated unknown-tool
                    # proposals mean the model is inventing tools — stop as
                    # policy_stop (truthful ceiling, never silent fallthrough).
                    _tracker.record_tool_outcome(success=False, unknown_tool=True)
                    if _tracker.check_error_stops() == "policy_stop":
                        return await _terminal_card(
                            f"ReAct run stopped: repeated unknown-tool requests "
                            f"({_tracker.unknown_tool_count} unknown, e.g. '{tname}').",
                            "policy_stop")
                    continue
                # ── Argument validation (§8): schema/types/required/binding/size.
                _ok_args, _clean_args, _arg_errs = _validate_args(
                    td, args, workspace_id=str(workspace_id), tenant_id=_tenant, user_id=user_id)
                if not _ok_args:
                    logger.warning(f"ReAct: tool '{tname}' arguments rejected: {_arg_errs}")
                    with contextlib.suppress(Exception):
                        state.record_policy("react_arg_rejected", f"{tname}: {'; '.join(_arg_errs)[:300]}") if state is not None else None
                    messages.append({"role": "assistant", "content": content_str or None, "tool_calls": [tc]})
                    messages.append({"role": "tool", "tool_call_id": tc_id, "content": json.dumps({"status": "error", "tool": tname, "result": f"Invalid arguments: {'; '.join(_arg_errs[:4])}"})[:4000]})
                    try:
                        _fp1 = _tool_fp(tname, args if isinstance(args, dict) else {})
                        _tracker.tool_fingerprints.append(_fp1)
                        _record_round(tname, tc_id, _fp1, {}, "arg_rejected",
                                      f"Invalid arguments: {'; '.join(_arg_errs[:4])}", content_str)
                        await _snapshot_running()
                    except Exception:
                        pass
                    continue
                args = _clean_args
                # Enforce least-privilege: LLM output is untrusted, check against agent's allowed scopes (PATI/OWASP LLM06)
                from ..tools.executor import check_permission
                allowed = await check_permission(agent_allowed_scopes, td.required_scope)
                if not allowed:
                    logger.warning(f"ReAct: tool '{tname}' denied — scope {td.required_scope} not in agent allowed {agent_allowed_scopes}")
                    result = {"status": "error", "tool": tname, "result": f"Permission denied: scope {td.required_scope} not allowed for agent {agent_name}"}
                else:
                    # Enforceable AgentContract (Phase B §8): the runtime contract's
                    # tool allow-list is checked here, on the live path — a denied
                    # tool is never executed, regardless of what the LLM requested.
                    # The runtime contract is synthesized from the AgentCard +
                    # agent-declared tools (real tool names), never the doc seeds.
                    _contract_denied: str | None = None
                    try:
                        _contract = _runtime_contract(agent_name, agent, workspace_id=str(workspace_id) if workspace_id else None)
                        if _contract is not None:
                            _contract.check_tool(tname)
                    except Exception as _ce:
                        from ..services.agent_contracts import ContractViolation as _CV
                        if isinstance(_ce, _CV):
                            logger.warning(f"ReAct: contract denial for {agent_name}/{tname}: {_ce}")
                            _contract_denied = f"Contract denied: {tname} not allowed for agent {agent_name}"
                        else:
                            logger.debug(f"ReAct: contract check skipped: {_ce}")
                    if _contract_denied is not None:
                        result = {"status": "error", "tool": tname, "result": _contract_denied}
                    else:
                        # Approval parity with the static path (§14): consume a
                        # pre-existing approval for this exact tool+args, else
                        # create a PENDING request and pause with a durable card.
                        # Revalidation is inherent: execution happens only after
                        # an atomic consume + hash/HMAC verify at this moment.
                        from ..tools.executor import approval_gated_tools

                        _needs_approval = tname in approval_gated_tools()
                        if not _needs_approval:
                            # Read-only retrieval tools are inherently safe and exempt from destructive triage
                            from ..tools.definitions import ALL_TOOLS as _ALL_TOOLS
                            _tdef = _ALL_TOOLS.get(tname)
                            _is_readonly = (
                                _tdef is not None
                                and (_tdef.category in ("memory_read", "connector_read")
                                     or _tdef.required_scope.endswith(".read"))
                            ) or tname in {
                                "search_documents", "query_graph", "read_file",
                                "web_search", "scrape_company_insights", "browse_job_page",
                                "verify_application_link", "list_calendar_events",
                                "search_jobs", "calculate_semantic_ats_score",
                                "extract_missing_hard_skills", "audit_ats_formatting",
                            }
                            if not _is_readonly:
                                try:
                                    from ..services.jev_service import jev_service
                                    _is_dangerous = await jev_service.noul(tname, args)
                                    if _is_dangerous:
                                        logger.info(f"Jev System 1 flagged '{tname}' as dangerous/requiring approval")
                                        _needs_approval = True
                                except Exception as _je:
                                    logger.debug(f"Jev safety check skipped: {_je}")

                        if _needs_approval:
                            _appr = await _react_approval_gate(
                                tname, args, agent_name, str(workspace_id), user_id, db, corr)
                            if _appr.get("approved"):
                                _rec.approvals_consumed += 1
                                try:
                                    if state is not None:
                                        state.approvals_consumed.append(str(_appr.get("approval_id") or ""))
                                except Exception:
                                    pass
                                with contextlib.suppress(Exception):
                                    _seen_tool_calls.append({"id": tc_id, "type": "function",
                                                             "function": {"name": tname, "arguments": args}})
                                await _broadcast_ws(workspace_id, "AGENT_TOOL_EXECUTION", {
                                    "agent": agent_name,
                                    "run_id": str(run_id),
                                    "tool": tname,
                                    "args": args,
                                    "status": "executing",
                                })
                                try:
                                    result = await _exec_tool(td, args, agent_id=agent_name, agent_scopes=agent_allowed_scopes, workspace_id=workspace_id)
                                except Exception as e:
                                    from .react_policy import classify_tool_failure as _ctf
                                    _cls, _why = _ctf(e)
                                    result = {"status": "error", "tool": tname, "result": str(e)[:2000], "failure_class": _cls}
                                await _broadcast_ws(workspace_id, "AGENT_TOOL_EXECUTION", {
                                    "agent": agent_name,
                                    "run_id": str(run_id),
                                    "tool": tname,
                                    "status": result.get("status", "error"),
                                    "result_summary": str(result.get("result", ""))[:200],
                                })
                            elif _appr.get("approval_id"):
                                _rec.approvals_requested += 1
                                try:
                                    if state is not None:
                                        state.record_policy("react_approval_requested",
                                                            f"{tname}:{_appr.get('approval_id')}")
                                except Exception:
                                    pass
                                logger.info(f"REACT_APPROVAL_PAUSE correlation={corr} run={run_id} tool={tname} approval={_appr.get('approval_id')}")
                                with contextlib.suppress(Exception):
                                    _record_round(tname, tc_id, _tool_fp(tname, args), args,
                                                  "approval_pending",
                                                  f"Tool '{tname}' requires approval — awaiting approval.",
                                                  content_str)
                                _pause: dict[str, Any] = {
                                    "agent_name": agent_name,
                                    "action": "request_approval",
                                    "confidence": 0.9,
                                    "result": {
                                        "summary": f"Tool '{tname}' requires approval — awaiting approval.",
                                        "details": None,
                                        "proposals": [{"tool": tname, "approval_id": _appr.get("approval_id"),
                                                       "requires_approval": True, "approval_type": tname}],
                                        "questions": [],
                                    },
                                    "prompt_manifest": prompt_manifest,
                                    "approval": {"approval_id": _appr.get("approval_id"), "tool": tname, "status": "pending"},
                                }
                                return await _finish("approval_paused", _pause, snapshot_status="awaiting_approval")
                            else:
                                result = {"status": "error", "tool": tname, "result": f"Approval required for {tname} — approval service unavailable, refusing (fail-closed)"}
                        else:
                            with contextlib.suppress(Exception):
                                _seen_tool_calls.append({"id": tc_id, "type": "function",
                                                         "function": {"name": tname, "arguments": args}})
                            await _broadcast_ws(workspace_id, "AGENT_TOOL_EXECUTION", {
                                "agent": agent_name,
                                "run_id": str(run_id),
                                "tool": tname,
                                "args": args,
                                "status": "executing",
                            })
                            try:
                                result = await _exec_tool(td, args, agent_id=agent_name, agent_scopes=agent_allowed_scopes, workspace_id=workspace_id)
                            except Exception as e:
                                from .react_policy import classify_tool_failure as _ctf
                                _cls, _why = _ctf(e)
                                result = {"status": "error", "tool": tname, "result": str(e)[:2000], "failure_class": _cls}
                            await _broadcast_ws(workspace_id, "AGENT_TOOL_EXECUTION", {
                                "agent": agent_name,
                                "run_id": str(run_id),
                                "tool": tname,
                                "status": result.get("status", "error"),
                                "result_summary": str(result.get("result", ""))[:200],
                            })
                # Post-execution bookkeeping: fingerprints, budgets, mirror, checkpoint.
                _status = str(result.get("status", "error"))
                try:
                    _fp2 = _tool_fp(tname, args)
                    _tracker.tool_fingerprints.append(_fp2)
                    _tracker.tool_calls += 1
                    _rec.tool_calls += 1
                    with contextlib.suppress(Exception):
                        _tokens_est += estimate_tokens(json.dumps(result, default=str)[:8000])
                    if _status != "success":
                        _rec.tool_failures += 1
                    else:
                        _consecutive_denials = 0
                    if _status == "error" and ("denied" in str(result.get("result", "")).lower()
                                              or "not allowed" in str(result.get("result", "")).lower()):
                        _consecutive_denials += 1
                    if state is not None:
                        with contextlib.suppress(Exception):
                            state.record_tool_call(tname, _fp2, _status)
                except Exception:
                    _fp2 = ""
                if _consecutive_denials >= 3:
                    try:
                        if state is not None:
                            state.record_policy("react_policy_stop", f"{tname} denied x3")
                    except Exception:
                        pass
                    return await _terminal_card(f"ReAct run stopped: tool '{tname}' repeatedly denied by policy.", "policy_denied")
                # Consecutive-error early stop: a streak of tool failures
                # (hallucinated args, broken tools, mixed denials) ends the
                # run as policy_stop instead of burning all remaining rounds.
                # Placed after the denial check so the specific denial card
                # keeps priority for pure-denial streaks.
                _tracker.record_tool_outcome(success=(_status == "success"))
                if _tracker.check_error_stops() == "policy_stop":
                    return await _terminal_card(
                        f"ReAct run stopped: {_tracker.consecutive_tool_errors} "
                        f"consecutive tool errors (last: '{tname}').",
                        "policy_stop")
                # Feed tool result back to LLM — TOOL-002: sanitize tool output, never treat as instructions
                # OpenAI expects assistant with tool_calls + tool role; Anthropic uses tool_result blocks — we add both forms for compat
                try:
                    from ..utils.sanitize import looks_like_prompt_injection, sanitize_tool_output

                    raw_tool_str = json.dumps(result)
                    if looks_like_prompt_injection(raw_tool_str):
                        logger.warning(f"ReAct: tool '{tname}' output flagged as potential prompt injection — sanitizing")
                    sanitized_content = sanitize_tool_output(raw_tool_str, tool_name=tname)
                except Exception:
                    sanitized_content = json.dumps(result)[:4000]
                try:
                    from ..services.prompt_compiler import quarantine
                    quarantined_tool_output, _ = quarantine(sanitized_content, source=f"tool:{tname}")
                except Exception:
                    quarantined_tool_output = f"<untrusted-data source=\"tool:{tname}\">\n{sanitized_content}\n</untrusted-data>"
                messages.append({"role": "assistant", "content": content_str or None, "tool_calls": [tc]})
                messages.append({"role": "tool", "tool_call_id": tc_id, "content": quarantined_tool_output})
                # Durable per-tool checkpoint (resume replays, never re-executes).
                try:
                    if state is not None:
                        with contextlib.suppress(Exception):
                            state.record_observation(quarantined_tool_output)
                    _record_round(tname, tc_id, _fp2, args, _status, quarantined_tool_output, content_str)
                    await _snapshot_running()
                except Exception:
                    pass
                # Keep content for next round's synthesis

            # Loop continues — LLM will synthesise after seeing tool outputs
            try:
                _obs_tail = ""
                for _m in reversed(messages):
                    if isinstance(_m, dict) and _m.get("role") == "tool":
                        _obs_tail = str(_m.get("content", ""))
                        break
                if _obs_tail:
                    from .loop_safety import fingerprint as _fp3
                    _tracker.observation_fingerprints.append(_fp3(_obs_tail))
                    if _tracker.detect_no_progress(len(_round_records)) == "no_progress":
                        return await _terminal_card("ReAct run stopped: no progress across tool observations.", "no_progress")
            except Exception:
                pass
        # Rounds exhausted without an answer: deterministic stop. Returning None
        # claims nothing and lets the static ladder attempt the task.
        await _finish("max_rounds", None)
        return None
    except Exception as e:
        logger.warning(f"ReAct loop exception: {e}")
        with contextlib.suppress(Exception):
            await _finish("failure", None)
        return None


# ── Act ─────────────────────────────────────────────────────────────

async def act_phase(plan: dict[str, Any], request: AgentRequest, on_token: Any = None, state: Any | None = None) -> dict[str, Any]:
    # Otel span for act phase (mirrors plan_phase)
    _act_cm = None
    try:
        from ..infrastructure.agent_observability import agent_span as _act_span
        _act_cm = _act_span("loop.act", agent=request.agent_name)
    except Exception:
        _act_cm = None
    if _act_cm is None:
        import contextlib as _cl2
        _act_cm = _cl2.nullcontext()
    with _act_cm:
        return await _act_phase_inner(plan, request, on_token, state)


async def _skill_directive_if_present(
    workspace_id: Any,
    *,
    tenant_id: Any = None,
    user_id: Any = None,
    agent_name: str = "",
    allowed_scopes: list[str] | None = None,
    user_message: str = "",
    pinned_skill: Any = None,
    usage_run_id: str | None = None,
) -> tuple[str, list[str]]:
    """Resolve the workspace skill directive for a dispatch path.

    Single seam shared by the ReAct prompt assembly and the static dispatch
    fallback: opens a short-lived ``scoped_session`` bound to the request
    identity (F-0 — the caller's ``db`` cannot answer this read; the buffered
    chat route passes ``db=None`` outright and the stream route's session has
    already committed, so on PostgreSQL the RLS GUCs are gone and the query
    returns zero rows while raising nothing), then calls
    ``build_skill_directive``.

    Returns ``(directive_text, injected_names)``. An empty ``workspace_id``
    resolves nothing at all — no ``scoped_session`` is opened. Any failure is
    swallowed, because a skills lookup must never take down an agent run; the
    caller treats ``("", [])`` as "no directive" and the prompt stays
    byte-identical.

    The imports are function-local on purpose: they are read at call time, so
    a test patching the module attribute actually intercepts.
    """
    if not workspace_id:
        return "", []
    try:
        from ..database import scoped_session
        from ..services.skill_injection import build_skill_directive

        async with scoped_session(
            workspace_id=str(workspace_id),
            tenant_id=str(tenant_id) if tenant_id else None,
            user_id=str(user_id) if user_id else None,
            require=False,
        ) as _skill_db:
            _skill_directive = await build_skill_directive(
                _skill_db,
                workspace_id,
                agent_name=agent_name,
                allowed_scopes=allowed_scopes if allowed_scopes is not None else [],
                user_message=user_message,
                pinned_skill=pinned_skill,
                usage_run_id=usage_run_id,
            )
        # Audit every decision, not just the injected ones: a skill that
        # silently fails to apply is indistinguishable from one that was
        # never configured, which is exactly the bug this makes visible.
        _injected = ",".join(_skill_directive.injected) or "-"
        logger.info(
            "SKILL_INJECTION agent=%s workspace=%s injected=[%s]",
            agent_name,
            workspace_id,
            _injected,
        )
        for _skip in _skill_directive.skipped:
            logger.info(
                "SKILL_INJECTION agent=%s skipped=%s=%s required_scope=%s",
                agent_name,
                _skip.name,
                _skip.reason,
                _skip.detail or "-",
            )
        return _skill_directive.text, list(_skill_directive.injected or [])
    except Exception as _si_exc:
        logger.warning("Skill injection skipped (prompt unchanged): %s", _si_exc)
        return "", []


def _mark_static_skill_directive(result: Any, injected: list[str] | None = None) -> Any:
    """Stamp skill-directive provenance onto a static dispatch result.

    ``injected`` lists the skills whose directive text was genuinely appended
    to the dispatched message; non-empty → "applied" plus the names. On the
    failure branches no directive reached the model, so the stamp stays
    "not_applied" (setdefault keeps any value already present).
    """
    if isinstance(result, dict):
        payload = result.get("result")
        if isinstance(payload, dict):
            provenance = payload.setdefault("provenance", {})
            if isinstance(provenance, dict):
                if injected:
                    provenance["skill_directive"] = "applied"
                    provenance["skill_directive_injected"] = list(injected)
                else:
                    provenance.setdefault("skill_directive", "not_applied")
    return result


def _coerce_agent_context(raw: Any) -> Any:
    if isinstance(raw, dict):
        try:
            from .base import AgentContext

            return AgentContext(**raw)
        except Exception:
            return raw
    return raw


async def _act_phase_inner(plan: dict[str, Any], request: AgentRequest, on_token: Any = None, state: Any | None = None) -> dict[str, Any]:
    agent = request.agent
    message = plan.get("message", request.message)
    qa_feedback = plan.get("qa_feedback")
    if isinstance(qa_feedback, list) and qa_feedback:
        _fb = "; ".join(str(x)[:160] for x in qa_feedback[:5])
        message = f"{message}\n\n[Previous output failed QA validation ({_fb}). Address these issues directly.]"
    agent_context = _coerce_agent_context(plan.get("agent_context"))
    # Enrich message with RAG context if available (plan_phase injected it)
    # Context engineering cap: keep RAG prompt at most 2000 chars to prevent explosion
    context_prompt = plan.get("context_prompt", "")
    # Recalled workspace memory, rendered with traceable ids and framed as
    # retrieved-not-instructed. This is the path that actually reaches the model:
    # plan_phase stores `rag_context` on the plan, and `_try_react_loop` receives
    # the enriched message this function builds below.
    _recalled = _render_memory_context((plan.get("rag_context") or {}).get("memories") or [])
    if _recalled:
        # Prepended, not appended: context_prompt is truncated to the RAG token
        # budget immediately below, so trailing content is the first thing to be
        # dropped. Recalled memory is the highest-value part of this block.
        context_prompt = f"{_recalled}\n\n{context_prompt}" if context_prompt else _recalled
    if context_prompt:
        try:
            from ..infrastructure.context_budget import calculate_budget, truncate_text_to_tokens

            budget = calculate_budget(total_budget=8192)
            context_prompt = truncate_text_to_tokens(context_prompt, max_tokens=budget.rag_cap)
        except Exception:
            if len(context_prompt) > 2000:
                context_prompt = context_prompt[:2000] + " …[truncated context]"
        try:
            from ..services.prompt_compiler import quarantine
            quarantined_ctx, _ = quarantine(context_prompt, source="rag_context")
        except Exception:
            quarantined_ctx = f"<untrusted-data source=\"rag_context\">\n{context_prompt}\n</untrusted-data>"
        message = f"{message}\n\n[Context from knowledge graph & documents:\n{quarantined_ctx}]"
    agent_type = type(agent).__name__
    agent_name = request.agent_name

    logger.info(f"ACT: dispatching to {agent_type}")

    # ── Rate limit check ────────────────────────────────────────
    # P1 (ReAct productionization): EVERY post-acquire return path must
    # release exactly once. The ReAct-success and ceiling early-returns below
    # used to bypass the static path's finally-release, leaking one
    # concurrency slot per successful ReAct act (self-DoS after 5 calls).
    _act_released = False

    async def _act_release_once() -> None:
        nonlocal _act_released
        if _act_released:
            return
        _act_released = True
        with contextlib.suppress(Exception):
            await _rate_limiter.release(agent_name)

    if not await _rate_limiter.acquire(agent_name):
        return {
            "agent_name": agent_name,
            "action": "error",
            "confidence": 0.0,
            "result": {
                "summary": f"Rate limit exceeded for agent '{agent_name}'",
                "details": None,
                "proposals": [],
                "questions": [],
            },
        }

    # ── Spend & quota gate (Wave 1) — one check covers static + ReAct + stream ──
    ceiling_msg, ceiling_kind = await _check_spend_and_quota(request.workspace_id, agent_name)
    if ceiling_msg:
        await _act_release_once()
        return _ceiling_error_card(agent_name, ceiling_msg, ceiling_kind)

    # ── MODEL-001: auto-route per-agent task_type → model hint (logged, does not override explicit model)
    try:
        from ..services.model_router import AGENT_TASK_TYPE_MAP, TASK_MODEL_MAP

        task_hint = AGENT_TASK_TYPE_MAP.get(agent_name, "document_summarize")
        tier_hint = TASK_MODEL_MAP.get(task_hint, "balanced")
        logger.debug(f"MODEL ROUTE: agent={agent_name} hint={task_hint}→{tier_hint}")
        # Hint is surfaced via log/metric; llm_service will use its own selection when task_type is threaded
    except Exception:
        pass

    # ── Dynamic ReAct (LLM-driven tool calling) — opt-in via AGENT_REACT_ENABLED ──
    # Static dispatch below is the deterministic primary path; ReAct is best-effort.
    if settings.agent_react_enabled:
        try:
            react_result = await _try_react_loop(
                agent,
                message,
                request.workspace_id,
                agent_name,
                on_token=on_token,
                context=agent_context,
                user_id=getattr(request, "user_id", None),
                db=getattr(request, "db", None),
                correlation_id=getattr(request, "correlation_id", None),
                request_id=str(getattr(request, "id", "")) or None,
                state=state,
                tenant_id=getattr(request, "tenant_id", None),
                pinned_skill=getattr(request, "pinned_skill", None),
                temperature=getattr(request, "temperature", None),
                reasoning_effort=getattr(request, "reasoning_effort", None),
                model=getattr(request, "model", None),
                provider=getattr(request, "provider", None),
            )
            if react_result is not None:
                logger.info(f"ACT: ReAct loop succeeded for {agent_name}")
                await _act_release_once()
                return react_result
        except Exception as e:
            logger.warning(f"ReAct dispatch failed, falling back to static: {e}")

    # ── Circuit breaker + timeout (static dispatch fallback) ─────
    # Convergence note (ADR-037): static path now mirrors executor audit/timeout
    # semantics so both tiers share permission + observability. Future: route
    # static via execute_tool with a synthetic ToolDefinition per agent.
    cb = _get_circuit_breaker(agent_name)
    timeout = settings.agent_timeout_seconds
    import time as _time

    _static_start = _time.monotonic()
    # Helper to emit unified audit (mirrors executor._audit_log)
    def _audit_static(success: bool, err: str | None = None):
        try:
            from ..tools.executor import _audit_log as _exec_audit
            _exec_audit(agent_name, f"agent:{agent_type}", request.workspace_id, success, int((_time.monotonic() - _static_start) * 1000), err)
        except Exception:
            pass

    try:
        # Task 8: the static ladder now mirrors the ReAct prompt seam. The
        # directive is appended to the dispatched message quarantined, exactly
        # like the RAG append — UNTRUSTED workspace text must never ride the
        # trusted system block or unfenced message body. Scopes derive from
        # the agent card's declared tools resolved against ALL_TOOLS — the
        # same fallback shape the ReAct seam's discovery uses; any resolution
        # failure leaves the grant empty, and a skill whose required_scope is
        # not granted never injects (fail-closed).
        _static_scopes: list[str] = []
        try:
            from .card_registry import get_agent_card

            _card = getattr(agent, "card", None) or get_agent_card(agent_name)
            _declared = {t.name for t in getattr(agent, "tools", []) or []}
            if _card and getattr(_card, "tools", None):
                _declared |= set(_card.tools)
            _static_scopes = [
                td.required_scope
                for td in ALL_TOOLS.values()
                if td.name in _declared and td.required_scope
            ]
        except Exception:
            _static_scopes = []
        _skill_text, _skill_injected = await _skill_directive_if_present(
            request.workspace_id,
            tenant_id=getattr(request, "tenant_id", None),
            user_id=getattr(request, "user_id", None),
            agent_name=agent_name,
            allowed_scopes=_static_scopes,
            user_message=message,
            pinned_skill=getattr(request, "pinned_skill", None),
            usage_run_id=str(getattr(request, "id", "")) or None,
        )
        if _skill_text:
            try:
                from ..services.prompt_compiler import quarantine

                _skill_quarantined, _ = quarantine(_skill_text, source="workspace_skills")
            except Exception:
                # FIFO: manual fence preserves the boundary if the compiler
                # itself is broken — raw workspace text still never ships bare.
                _skill_quarantined = (
                    '<untrusted-data source="workspace_skills">\n'
                    f"{_skill_text}\n"
                    "</untrusted-data>"
                )
            message = f"{message}\n\n[Workspace skills:\n{_skill_quarantined}]"
        result = await asyncio.wait_for(
            cb.call(_dispatch_agent(agent_type, agent, message, request, context=agent_context)),
            timeout=timeout,
        )
        # Audit success — log action + summary size, never payload
        try:
            _audit_static(True, None)
            logger.info(f"AUDIT static_success agent={agent_name} type={agent_type} action={result.get('action')} workspace={request.workspace_id}")
        except Exception:
            pass
        return _mark_static_skill_directive(result, injected=_skill_injected)
    except CircuitBreakerOpenError:
        _audit_static(False, "circuit_open")
        logger.warning(f"Circuit breaker OPEN for {agent_name}, using fallback")
        return _mark_static_skill_directive(await agent.fallback())
    except TimeoutError:
        _audit_static(False, f"timeout_{timeout}s")
        logger.error(f"Agent {agent_name} timed out after {timeout}s")
        # Dispatch DID happen with the enriched message, so the append is not
        # retroactively erased — the timeout branch carries the injection too.
        return _mark_static_skill_directive({
            "agent_name": agent_name,
            "action": "error",
            "confidence": 0.0,
            "result": {
                "summary": f"Agent '{agent_name}' timed out after {timeout}s",
                "details": None,
                "proposals": [],
                "questions": [],
            },
        }, injected=_skill_injected)
    except AgentRateLimitError:
        _audit_static(False, "rate_limited")
        return _mark_static_skill_directive({
            "agent_name": agent_name,
            "action": "error",
            "confidence": 0.0,
            "result": {
                "summary": f"Rate limit exceeded for agent '{agent_name}'",
                "details": None,
                "proposals": [],
                "questions": [],
            },
        })
    except Exception as exc:
        _audit_static(False, str(exc)[:200])
        logger.exception(f"ACT phase failed: {exc}")
        return _mark_static_skill_directive({
            "agent_name": agent_name,
            "action": "error",
            "confidence": 0.0,
            "result": {"summary": f"Execution error: {exc}", "details": None, "proposals": [], "questions": []},
        })
    finally:
        await _act_release_once()


def _dispatch_agent(agent_type: str, agent: BaseAgent, message: str, request: AgentRequest, context: Any | None = None):
    """Return a coroutine for the given agent type (used by circuit breaker).

    Handles all 8 canonical MVP agents + 14 enterprise agents.
    Enterprise routing uses both class-name (agent_type) and registry key (request.agent_name)
    for robustness whether the caller used explicit routing or classification.
    """
    # Normalise for enterprise routing: registry key is lower-case (career, github, etc.)
    registry_key = (request.agent_name or "").lower()
    msg_lower = message.lower()
    keywords = [w for w in message.split() if len(w) > 2]

    # ── Zero-Trust Agent Authorization Gate (AgentCard convergence) ──────
    from .card_registry import card_registry, get_agent_card
    card_name = request.agent_name or registry_key or agent_type
    card = getattr(agent, "card", None) or get_agent_card(card_name)
    if card is None:
        card = card_registry.get(registry_key) or card_registry.get(agent_type)
    if card is None:
        card = card_registry.get_or_create(card_name, agent)

    if card:
        card_status = getattr(card, "status", None) or (card.metadata.get("status") if hasattr(card, "metadata") else None) or "ACTIVE"
        if card_status != "ACTIVE":
            raise PermissionError(f"Agent '{card.name}' is inactive (status={card_status})")

    # ── Enforceable runtime contract (Phase B §8) ─────────────────────
    # Static handlers are policy-coded (approval lookups per action); the
    # runtime contract adds tool-identity observability. Missing tool identity
    # does not fail closed here — dynamic tool calls are gated separately in
    # the ReAct path and at the executor boundary (Phase A).
    _contract = _runtime_contract(
        request.agent_name or card_name,
        agent,
        workspace_id=str(getattr(request, "workspace_id", None)) if getattr(request, "workspace_id", None) else None,
    )
    if _contract is None:
        logger.debug(f"No runtime contract tools for '{card_name}' — scope checks only")

    # ── Canonical MVP agents ──────────────────────────────────────────
    if agent_type == "OrganizationAgent" or registry_key == "organization":
        stable_docs = [{"filename": message}]
        # Organization file moves/renames are consequential — approval-gated per ADR-031
        async def _org_handler(has_approval: bool):
            result = await agent.execute([{"id": f"doc_{request.id}", "filename": message}])
            # Enrich proposals with approval metadata (human-in-loop)
            try:
                res = result.get("result", {}) if isinstance(result, dict) else {}
                props = res.get("proposals") if isinstance(res, dict) else None
                if isinstance(props, list) and props:
                    for p in props:
                        if isinstance(p, dict):
                            p.setdefault("requires_approval", not has_approval)
                            p.setdefault("approval_type", "file_organize")
                    if not has_approval:
                        result["action"] = "request_approval"
                        # Surface as approval card copy
                        if "result" in result and isinstance(result["result"], dict):
                            s = result["result"].get("summary", "")
                            if "awaiting approval" not in s.lower():
                                result["result"]["summary"] = f"{s} — awaiting approval."
                    else:
                        result["action"] = "execute"
                        logger.info(f"Organization APPROVED file_organize for {request.workspace_id}")
            except Exception as e:
                logger.warning(f"Organization approval enrichment failed: {e}")
            return result
        return _dispatch_with_approval(request, agent, "file_organize", _org_handler, payload={"docs": stable_docs})

    if agent_type == "ResumeAgent" or registry_key == "resume":
        # Pass only real profile fields from AgentContext; never fabricate
        # placeholder identity fields or treat raw prompt tokens as skills.
        raw_profile = (
            context.profile
            if (context and hasattr(context, "profile") and isinstance(context.profile, dict))
            else {}
        )
        profile = {k: v for k, v in raw_profile.items() if v is not None and v != ""}
        return agent.execute(profile)

    if agent_type == "ATSAgent" or registry_key == "ats":
        # Case-insensitive linear split on whitespace-delimited "vs"/"vs."
        # (supports multiline "resume\nvs\njob" without regex backtracking).
        split_at: tuple[int, int] | None = None
        for m in re.finditer(r"(?i)vs\.?", message):
            start, end = m.span()
            if start > 0 and end < len(message) and message[start - 1].isspace() and message[end].isspace():
                split_at = (start, end)
                break
        if split_at is not None:
            return agent.score(message[: split_at[0]].strip(), message[split_at[1] :].strip())
        return agent.score(message.strip(), "")

    if agent_type == "JobSearchAgent" or registry_key == "job_search":
        profile_skills = context.profile.get("skills") if (context and hasattr(context, "profile") and isinstance(context.profile, dict)) else None
        user_skills = profile_skills or keywords
        loc = None
        job_prefs = None
        if context and hasattr(context, "profile") and isinstance(context.profile, dict):
            loc = context.profile.get("location")
            job_prefs = context.profile.get("job_preferences") or context.profile.get("preferences")
        if not job_prefs and context and hasattr(context, "preferences"):
            job_prefs = context.preferences
        return agent.search(
            keywords=keywords,
            user_skills=user_skills,
            rejected_job_ids=[],
            location=loc,
            workspace_id=request.workspace_id,
            preferences=job_prefs,
        )

    if agent_type == "ApplicationAgent" or registry_key == "application":
        company_name = "Specified Company"
        match = re.search(r"\b(?:at|for)\s+([A-Z][A-Za-z0-9&]+)", message)
        if match:
            company_name = match.group(1)
        stable_job = {"title": message, "company": company_name}
        user_prof = (context.profile if context and hasattr(context, "profile") and isinstance(context.profile, dict) else None) or {"name": "User", "skills": []}
        master_res = (context.master_resume if context and hasattr(context, "master_resume") and isinstance(context.master_resume, dict) else None) or {}
        resume_str = json.dumps(master_res) if master_res else ""
        return _dispatch_with_approval(
            request,
            agent,
            "job_application",
            lambda has_approval: agent.prepare(
                job={"id": f"job_{request.id}", **stable_job}, resume_text=resume_str, user_profile=user_prof, has_approval=has_approval
            ),
            payload={"job": stable_job},
        )

    if agent_type in ("GmailAgent", "GmailAgentHandler") or registry_key == "gmail":
        emails = [{"id": f"email_{request.id}", "subject": message, "sender": "unknown", "body": message}]
        # Gmail is draft-only, no approval needed — classify directly
        return agent.classify_emails(emails=emails)

    if agent_type in ("DriveAgent", "DriveAgentHandler") or registry_key == "drive":
        # Drive sync can write documents/episodic — gate ingestion behind approval (suggest vs execute)
        async def _drive_handler(has_approval: bool):
            result = await agent.process(request)
            # Drive is read-heavy; only gate actual ingestion. If not approved, downgrade to suggest with notice
            if not has_approval and isinstance(result, dict):
                act = result.get("action")
                if act == "suggest":
                    # Ensure summary notes approval needed for writes without breaking read path
                    try:
                        r = result.get("result", {})
                        if isinstance(r, dict) and r.get("summary") and "ingested" in str(r.get("summary", "")).lower():
                            r["summary"] = str(r["summary"]) + " (ingestion requires approval for new files)"
                    except Exception:
                        pass
            return result
        return _dispatch_with_approval(request, agent, "drive_sync", _drive_handler, payload={"action": "drive_sync"})

    if agent_type == "ConversationAgent" or registry_key == "conversation":
        return agent.execute(
            content=message,
            source_type="user_input",
            source_id=f"input_{request.id}",
            workspace_id=request.workspace_id,
        )

    if agent_type == "SchedulerAgent" or registry_key == "scheduler":
        _SCHED_GREETINGS = frozenset([
            "hi", "hello", "hey", "hlo", "hola", "howdy", "greetings", "sup", "yo",
            "help", "what's up", "how are you",
        ])
        _raw_sched = re.split(r"\n\n\[Context from", message, maxsplit=1)[0].strip().lower()
        _msg_sched = re.sub(r"^[@/]\w+\s*", "", _raw_sched).strip().rstrip("!?.,'\"")
        if _msg_sched in _SCHED_GREETINGS or not _msg_sched:
            async def _sched_greeting():
                return {
                    "agent_name": "scheduler",
                    "action": "suggest",
                    "confidence": 0.95,
                    "result": {
                        "summary": "Hello! I'm your Scheduler Agent. I can help manage calendar events, track deadlines, and detect scheduling conflicts.",
                        "details": None,
                        "proposals": [],
                        "questions": ["What event or deadline would you like me to schedule?"],
                        "action_chips": ["View upcoming events", "Schedule interview prep", "Check conflicts"],
                    },
                }
            return _sched_greeting()
        return _dispatch_with_approval(
            request,
            agent,
            "calendar_write",
            lambda has_approval: agent.check_conflicts(events=[], has_approval=has_approval),
            payload={"events": []},
        )

    if agent_type in ("MemoryAgent", "MemoryAgentHandler") or registry_key == "memory":
        # Greeting shortcut — social messages produce no useful entity extraction;
        # return a friendly response so the chat feels alive.
        _GREETING_TOKENS = frozenset([
            "hi", "hello", "hey", "hlo", "hola", "howdy", "greetings", "sup", "yo",
            "hiya", "heyo", "heyy", "hihi", "hai", "heya", "namaste",
            "good morning", "good afternoon", "good evening", "good night",
            "how are you", "how r u", "how are u", "what's up", "whats up",
            "wassup", "wazzup", "wsp", "how's it going", "how is it going",
            "how's everything", "how's life", "how do you do",
            "bye", "goodbye", "see you", "later", "take care", "cya", "ttyl",
            "thanks", "thank you", "thx", "ty", "cheers",
        ])
        _msg_stripped = msg_lower.strip().rstrip("!?.,'\"")
        _is_greeting = _msg_stripped in _GREETING_TOKENS or any(
            _msg_stripped.startswith(p) for p in ("good morning", "good afternoon", "good evening", "good night", "how are", "how's")
        )
        if _is_greeting:
            _farewell_tokens = frozenset(["bye", "goodbye", "see you", "later", "take care", "cya", "ttyl"])
            _thanks_tokens = frozenset(["thanks", "thank you", "thx", "ty", "cheers"])
            if _msg_stripped in _farewell_tokens:
                _greeting_reply = "Goodbye! Come back anytime — I'm here whenever you need help."
            elif _msg_stripped in _thanks_tokens:
                _greeting_reply = "You're welcome! Is there anything else I can help you with?"
            else:
                _greeting_reply = (
                    "Hello! I can help you with:\n\n"
                    "- **Resumes** — tailor, score ATS, generate cover letters\n"
                    "- **Job Search** — find roles, research companies, prep interviews\n"
                    "- **Memory** — organize files, extract insights from documents\n"
                    "- **Planning** — schedule tasks, set reminders, manage your calendar\n"
                    "- **Coding** — review code, solve challenges, suggest improvements\n\n"
                    "What would you like to work on today?"
                )
            return {
                "agent_name": "memory",
                "action": "suggest",
                "confidence": 0.92,
                "result": {
                    "summary": _greeting_reply,
                    "details": None,
                    "proposals": [],
                    "questions": [],
                },
            }
        return agent.execute(
            content=message,
            source_type="user_input",
            source_id=f"input_{request.id}",
            workspace_id=request.workspace_id,
        )

    # ── Enterprise agents ─────────────────────────────────────────────
    if agent_type == "CareerAgent" or registry_key == "career":
        # Route to best Career method by keywords
        profile_skills = context.profile.get("skills") if (context and hasattr(context, "profile") and isinstance(context.profile, dict)) else None
        career_skills = profile_skills or keywords
        if any(kw in msg_lower for kw in ["gap", "missing skill", "skill gap"]):
            return agent.identify_skill_gaps(current_skills=career_skills, target_role=message[:120])
        if any(kw in msg_lower for kw in ["course", "recommend", "learn", "training"]):
            return agent.recommend_courses(skill_gaps=career_skills)
        return agent.analyze_career_path(current_role=message[:120] or "Current Role", skills=career_skills, target_role=None)

    if agent_type == "LearningAgent" or registry_key == "learning":
        if any(kw in msg_lower for kw in ["progress", "track", "completed"]):
            return agent.track_progress(completed_items=[message], current_goal=None)
        if any(kw in msg_lower for kw in ["material", "resource", "book", "article"]):
            return agent.recommend_materials(skill=message[:80] or "general", goal=None)
        # Default: course search
        topic = message.strip() or "general"
        return agent.search_courses(topic=topic, level="beginner")

    if agent_type == "ResearchAgent" or registry_key == "research":
        if any(kw in msg_lower for kw in ["trend", "emerging", "future"]):
            return agent.spot_trends(domain=message[:100] or "technology", timeframe="6 months")
        if any(kw in msg_lower for kw in ["industry", "market", "sector"]):
            return agent.analyze_industry(industry=message[:100] or "technology")
        return agent.research_company(company_name=message[:100] or "Acme Corp")

    if agent_type == "GitHubAgent" or registry_key == "github":
        # Try to extract username / repo from message
        username = message.strip().split()[0][:39] if message.strip() else "octocat"
        if "/" in message and any(c in message for c in ["/"]):
            # Looks like owner/repo
            repo = message.strip().split()[0]
            if "/" in repo:
                return agent.get_repo_stats(repo_full_name=repo)
        if any(kw in msg_lower for kw in ["repo", "repository", "stats"]):
            return agent.get_repo_stats(repo_full_name=username if "/" in username else f"{username}/repo")
        if any(kw in msg_lower for kw in ["skill", "assess"]):
            return agent.assess_skills(username=username)
        return agent.analyze_profile(username=username)

    if agent_type == "CodingAgent" or registry_key == "coding":
        if any(kw in msg_lower for kw in ["review", "check code", "audit code"]):
            return agent.review_code(code_snippet=message, language="python")
        if any(kw in msg_lower for kw in ["practice", "generate", "exercise"]):
            return agent.generate_practice(topics=keywords or ["algorithms"], difficulty="medium")
        return agent.solve_challenge(problem_statement=message, language="python")

    if agent_type == "ReminderAgent" or registry_key == "reminder":
        if any(kw in msg_lower for kw in ["priority", "sort", "prioritize"]):
            return agent.sort_by_priority(items=[{"name": message, "due_date": "soon"}])
        if any(kw in msg_lower for kw in ["follow", "schedule"]):
            return agent.schedule_followup(context=message)
        return agent.check_deadlines(tasks=[{"name": message, "due_date": "2026-08-30", "priority": "medium"}])

    if agent_type == "AnalyticsAgent" or registry_key == "analytics":
        if any(kw in msg_lower for kw in ["report", "generate report"]):
            return agent.generate_report(report_type=message[:60] or "activity", data_sources=["activity"], period="30d")
        if any(kw in msg_lower for kw in ["application", "funnel", "conversion"]):
            return agent.analyze_applications(applications=[{"role": message[:60], "company": "Unknown", "status": "applied"}])
        return agent.get_activity_trends(metrics=keywords or ["activity"], period="30d")

    if agent_type == "RecommendationAgent" or registry_key == "recommendation":
        rec_skills = (context.profile.get("skills") if (context and hasattr(context, "profile") and isinstance(context.profile, dict)) else None) or keywords or [message[:40]]
        rec_prefs = (
            context.profile.get("job_preferences")
            if (context and hasattr(context, "profile") and isinstance(context.profile, dict))
            else None
        ) or (context.preferences if context and hasattr(context, "preferences") else None)
        if any(kw in msg_lower for kw in ["connection", "network", "mentor"]):
            return agent.suggest_connections(profile={"title": message[:60], "industry": "General"})
        if any(kw in msg_lower for kw in ["content", "article", "curate"]):
            return agent.curate_content(interests=keywords or [message[:40]])
        return agent.match_jobs(profile={"skills": rec_skills, "experience": message[:120]}, preferences=rec_prefs)

    if agent_type == "ReflectionAgent" or registry_key == "reflection":
        if any(kw in msg_lower for kw in ["goal", "track goal"]):
            return agent.track_goals(goals=[{"name": message[:60], "target": "Q4", "progress": 50}])
        if any(kw in msg_lower for kw in ["monthly", "month"]):
            return agent.monthly_review(monthly_data={"applications": 5, "connections": 3, "skills_added": 2})
        return agent.generate_weekly_digest(activity_log=[{"action": message, "date": "2026-08-22"}])

    if agent_type == "SecurityAgent" or registry_key == "security":
        if any(kw in msg_lower for kw in ["access log", "access", "log"]):
            return agent.analyze_access_logs(logs=[{"user": "user", "resource": message[:60], "ip": "127.0.0.1", "time": "now"}])
        if any(kw in msg_lower for kw in ["monitor", "activity"]):
            return agent.monitor_activity(recent_actions=[{"action": message, "user": "user", "time": "now"}])
        return agent.scan_for_pii(content=message)

    if agent_type == "ConnectorAgent" or registry_key == "connector":
        if any(kw in msg_lower for kw in ["setup", "guide", "configure"]):
            return agent.guide_setup(connector_name=message[:60] or "generic")
        if any(kw in msg_lower for kw in ["health", "monitor", "status"]):
            return agent.monitor_health(connectors=[{"name": message[:40], "status": "unknown"}])
        return agent.discover_connectors(category=None, search_query=message)

    if agent_type == "PluginAgent" or registry_key == "plugin":
        if any(kw in msg_lower for kw in ["update", "manage update"]):
            return agent.manage_updates(installed_plugins=[{"name": message[:40], "version": "1.0.0"}])
        if any(kw in msg_lower for kw in ["compat", "check compat"]):
            return agent.check_compatibility(plugin_name=message[:40] or "plugin", current_version="1.0.0", environment={})
        return agent.browse_plugins(category=None, query=message)

    if agent_type == "PlanningAgent" or registry_key == "planning":
        plan_exp = (context.profile.get("experience") if (context and hasattr(context, "profile") and isinstance(context.profile, dict)) else None)
        bg = (str(plan_exp) if plan_exp else None) or message[:200]
        if any(kw in msg_lower for kw in ["milestone", "milestone", "checkpoint"]):
            return agent.suggest_milestones(roadmap={"title": message[:80]}, timeline_months=12)
        if any(kw in msg_lower for kw in ["resource", "recommend"]):
            return agent.recommend_resources(topic=message[:80] or "career", skill_level="intermediate")
        return agent.build_roadmap(profile={"background": bg}, goals=[message[:120]])

    if agent_type == "MemoryConsolidatorAgent" or registry_key in ("consolidator", "memory_consolidator"):
        from ..agents.memory.consolidator import memory_consolidator
        return memory_consolidator.consolidate_trajectory(
            workspace_id=request.workspace_id,
            agent_name=request.agent_name,
            user_prompt=message,
            summary=message,
        )

    if agent_type == "WorkspaceAgent" or registry_key == "workspace":
        return agent.process(request)

    if agent_type == "CalendarAgent" or registry_key == "calendar":
        return agent.process(request)

    if agent_type == "InternshipAgent" or registry_key == "internship":
        return agent.process(request)

    if agent_type == "DocumentAgent" or registry_key == "document":
        return agent.process(request)

    if agent_type == "PDFAgent" or registry_key == "pdf":
        return agent.process(request)

    if agent_type == "SelfImprovementAgent" or registry_key == "self_improvement":
        return agent.process(request)

    if agent_type == "ConversationAgent" or registry_key == "conversation":
        return agent.execute(
            content=message,
            source_type="user_input",
            source_id=f"input_{request.id}",
            workspace_id=request.workspace_id,
        )

    # ── Dynamic Agent Dispatch Contract ──────────────────────────────
    # Any agent implementing the enterprise handle() or process() contract
    # dispatches dynamically rather than falling through to fallback.
    if hasattr(agent, "handle") and callable(agent.handle):
        return agent.handle(
            message=message,
            workspace_id=str(request.workspace_id) if request.workspace_id else None,
            user_id=str(getattr(request, "user_id", None)) if getattr(request, "user_id", None) else None,
            tenant_id=str(getattr(request, "tenant_id", None)) if getattr(request, "tenant_id", None) else None,
            context=context,
        )

    if hasattr(agent, "process") and callable(agent.process):
        return agent.process(request, context=context)

    logger.warning(
        "dispatch_unknown_agent",
        extra={"agent_type": agent_type, "request_id": str(request.id), "action": "fallback"},
    )
    return agent.fallback()


async def _dispatch_with_approval(
    request: AgentRequest,
    agent: BaseAgent,
    action_type: str,
    handler,
    payload: dict | None = None,
):
    """Dispatch an agent action that requires approval lookup."""
    approval = await lookup_approval(
        workspace_id=request.workspace_id,
        agent_name=request.agent_name,
        action_type=action_type,
        payload=payload,
        consume=True,
        db=getattr(request, "db", None),
    )
    has_approval = approval is not None and approval.get("status") in ("APPROVED", "CONSUMED")
    if has_approval:
        logger.info(f"APPROVAL CONSUMED: {approval['id']} for action {action_type}")
    return await handler(has_approval)


# ── Observe ─────────────────────────────────────────────────────────

async def observe_phase(act_result: dict[str, Any]) -> dict[str, Any]:
    _cm = None
    try:
        from ..infrastructure.agent_observability import agent_span as _os
        _cm = _os("loop.observe", action=act_result.get("action", ""))
    except Exception:
        _cm = None
    if _cm is None:
        import contextlib as _cl3
        _cm = _cl3.nullcontext()
    with _cm:
        result = act_result.get("result", {})
        logger.info(f"OBSERVE: action={act_result.get('action')}, summary={str(result.get('summary', ''))[:80]}")
        return {
            "observation": result.get("summary", ""),
            "action": act_result.get("action"),
            "confidence": act_result.get("confidence", 0.0),
            "payload": act_result,
        }


# ── Reflect ─────────────────────────────────────────────────────────

async def reflect_phase(request: AgentRequest, observe_result: dict[str, Any], iteration: int) -> ReflectResult:
    _cm = None
    try:
        from ..infrastructure.agent_observability import agent_span as _rs
        agent_val = getattr(request, "agent_name", "unknown")
        _cm = _rs("loop.reflect", agent=agent_val, iteration=iteration)
    except Exception:
        _cm = None
    if _cm is None:
        import contextlib as _cl4
        _cm = _cl4.nullcontext()
    with _cm:
        action = observe_result.get("action", "")
        confidence = observe_result.get("confidence", 0.0)

        logger.info(f"REFLECT: action={action}, confidence={confidence}, iteration={iteration}")

        if action == "execute":
            return ReflectResult(True, "Executed successfully")

        if action == "request_approval":
            return ReflectResult(True, "Approval required — proposal ready")

        if action == "suggest" and confidence >= 0.7:
            return ReflectResult(True, f"Good suggestion (confidence={confidence:.2f})")

        if action == "error":
            return ReflectResult(iteration >= 2, "Error - escalating" if iteration >= 2 else "Error - retrying")

        if action == "ask_clarification":
            return ReflectResult(
                iteration >= 2,
                "Clarification needed - escalating" if iteration >= 2 else "Need more info",
            )

        return ReflectResult(iteration >= 2, "Max iterations reached")


# ── Improve ─────────────────────────────────────────────────────────

async def improve_phase(state: LoopState, request: AgentRequest) -> AgentResponse:
    logger.info("IMPROVE: packaging final result and consolidating trajectory")

    final_summary = "Task completed"
    final_result_dict: dict[str, Any] = {}
    for i in range(2, -1, -1):
        key = f"observe_{i}"
        if key in state.phases:
            payload = state.phases[key].get("payload", {})
            res = payload.get("result", {})
            if isinstance(res, dict):
                final_summary = res.get("summary", "Task completed")
                final_result_dict = res
            elif isinstance(payload, dict):
                final_summary = payload.get("summary", "Task completed")
            break

    # Wave 5: Memory Learning Closure (Self-Improvement)
    # Best-effort by design: the primary op stays correct when learning fails,
    # but every learning outcome is explicitly observable (LEARNING_* logs +
    # learning_events ledger), never silently swallowed.
    try:
        from ..agents.memory.consolidator import memory_consolidator

        # Best-effort tenant resolution for learning binding (workspace-owned).
        _learn_tenant: str | None = None
        try:
            _db = getattr(request, "db", None)
            if _db is not None:
                import uuid as _uuid

                from sqlalchemy import select as _sel

                from ..models.schema import Workspace as _WS
                try:
                    _wrow = await _db.execute(
                        _sel(_WS.user_id).where(_WS.id == _uuid.UUID(str(request.workspace_id)))
                    )
                    _u = _wrow.scalar_one_or_none()
                    _learn_tenant = str(_u) if _u else None
                except Exception:
                    _learn_tenant = None
        except Exception:
            _learn_tenant = None
        _learn_corr = getattr(request, "correlation_id", None) or request.id
        _learn_event = f"traj:{request.id}"
        logger.info("LEARNING_IMPROVE_QUEUED correlation=%s workspace=%s agent=%s event=%s",
                    _learn_corr, str(request.workspace_id)[:8], request.agent_name, _learn_event)
        # Non-blocking trajectory consolidation into persistent workspace memory
        asyncio.create_task(
            memory_consolidator.consolidate_trajectory(
                workspace_id=request.workspace_id,
                agent_name=request.agent_name,
                user_prompt=request.message,
                summary=str(final_summary),
                event_id=_learn_event,
                tenant_id=_learn_tenant,
                correlation_id=_learn_corr,
                source="trajectory_feedback",
            )
        )
    except Exception as exc:
        logger.warning(f"LEARNING_IMPROVE_FAILED correlation={getattr(request, 'correlation_id', '?')} "
                       f"workspace={str(getattr(request, 'workspace_id', '?'))[:8]} error={exc}")

    merged_result = {"summary": str(final_summary), "details": None, "proposals": [], "questions": []}
    if final_result_dict:
        merged_result.update(final_result_dict)

    return AgentResponse(
        status="success",
        final_result=final_summary,
        action="suggest",
        result=merged_result,
    )


# ── Escalate ────────────────────────────────────────────────────────

async def escalate_to_user(state: LoopState) -> AgentResponse:
    logger.warning("ESCALATE: max iterations exceeded")
    return AgentResponse(
        status="escalated",
        final_result="max retries exceeded",
        action="ask_clarification",
        result={
            "summary": "Max retries exceeded — escalating to user.",
            "details": "The agent reached maximum iterations without reaching satisfied confidence.",
            "proposals": [],
            "questions": ["Would you like to provide additional details or try a different request?"],
        },
    )


# ── Streaming Loop — phase-by-phase SSE events ──────────────────────

from collections.abc import AsyncGenerator


async def run_agent_loop_stream(request: AgentRequest) -> AsyncGenerator[dict[str, Any], None]:
    """Streaming variant of run_agent_loop. Yields SSE-ready event dicts.

    Event types: intent, plan, act, observe, reflect, tool_start, approval_required,
    token, done, error. When ReAct is enabled and the LLM streams text deltas, `token`
    events carry REAL incremental provider output; otherwise (static dispatch) the
    final answer is typewriter-chunked as a fallback so clients always get a typewriter UX.
    Caller is responsible for mapping to SSE `event:` + `data:` framing.
    """
    logger.info(f"START stream loop: request={request.id}, agent={request.agent_name}")
    state = await load_or_create_state(request.id)

    # LOOP-RESUME-01: same resume trust as the buffered path (the stream
    # entry previously had neither this gate nor a terminal short-circuit).
    from .state import ForeignCheckpointError as _StreamFCE
    from .state import validate_resume_identity as _stream_validate

    try:
        _stream_validate(
            state,
            tenant_id=getattr(request, "tenant_id", None),
            workspace_id=getattr(request, "workspace_id", None),
            agent_id=getattr(request, "agent_name", None),
        )
    except _StreamFCE as _resume_exc:
        logger.warning(f"REFUSE foreign stream resume {request.id}: {_resume_exc}")
        yield {"event": "error", "data": {"status": "failed", "result": "Resume refused: checkpoint identity does not match this run"}}
        yield {"event": "done", "data": {"status": "failed", "result": "Resume refused: checkpoint identity does not match this run"}}
        return

    # Stream terminal short-circuit (parity with buffered resume): never
    # re-execute a terminal run's side effects.
    if state.is_terminal and state.termination_reason:
        logger.info(f"RESUME terminal stream run {request.id}: {state.status}/{state.termination_reason} — no re-execution")
        yield {"event": "done", "data": {"status": state.status, "result": "Task completed"}}
        return

    # Emit intent classification immediately (re-emit from router context if available)
    yield {"event": "intent", "data": {"agent": request.agent_name, "request_id": str(request.id)}}

    # Emit execution plan DAG if present on the request
    if getattr(request, "execution_plan", None):
        plan_obj = request.execution_plan
        plan_payload = plan_obj.model_dump() if hasattr(plan_obj, "model_dump") else (plan_obj.dict() if hasattr(plan_obj, "dict") else {"plan_id": getattr(plan_obj, "plan_id", "plan_default"), "subtasks": getattr(plan_obj, "subtasks", [])})
        yield {"event": "plan", "data": plan_payload}

    from .loop_safety import LoopSafetyTracker
    from .loop_safety import fingerprint as _fp

    max_iters = max(1, int(state.budgets.get("max_iterations", 3)))
    tracker = LoopSafetyTracker(
        max_iterations=max_iters,
        max_tool_calls=int(state.budgets.get("max_tool_calls", 12)),
        max_tokens=int(state.budgets.get("max_tokens", 12000)),
        max_cost_usd=float(state.budgets.get("max_cost_usd", 0.50)),
        max_duration_s=float(state.budgets.get("max_duration_s", 120.0)),
    )
    _qa_retry_next = False
    last_qa_issues: list[str] = []

    for iteration in range(max_iters):
        logger.info(f"--- Stream Iteration {iteration + 1}/{max_iters} ---")

        _budget_hit = tracker.check_budgets()
        if _budget_hit in ("tool_budget", "token_budget", "cost_budget", "timeout"):
            with contextlib.suppress(Exception):
                state.terminate("failed", _budget_hit)
            await save_checkpoint(state)
            msg = f"Run stopped: {_budget_hit} budget exhausted"
            yield {"event": "error", "data": {"status": "failed", "result": msg, "termination_reason": _budget_hit}}
            yield {"event": "done", "data": {"status": "failed", "result": msg, "termination_reason": _budget_hit}}
            return

        # §31 cooperative cancellation (stream path): same durable flag the
        # buffered loop honors. No new side effects after this point.
        try:
            _fresh = await load_or_create_state(request.id)
            if _fresh.cancel_requested:
                state.cancel_requested = True
                state.cancel_requested_at = _fresh.cancel_requested_at
        except Exception:
            pass
        if state.cancel_requested:
            with contextlib.suppress(Exception):
                state.terminate("cancelled", "user_cancel")
            await save_checkpoint(state)
            logger.info(f"CANCELLED stream run={request.id} iter={iteration} — no further side effects")
            yield {"event": "error", "data": {"status": "cancelled", "result": "Run cancelled by user request"}}
            yield {"event": "done", "data": {"status": "cancelled", "result": "Run cancelled by user request"}}
            return

        plan = await plan_phase(request, state)
        tracker.record_plan({"message": plan.get("message", ""), "agent": plan.get("agent_type", "")})
        if _qa_retry_next and last_qa_issues:
            plan["qa_feedback"] = list(last_qa_issues)
            last_qa_issues = []
        state.add_phase(f"plan_{iteration}", plan)
        await save_checkpoint(state)
        yield {"event": "plan", "data": {"iteration": iteration, "plan": plan}}

        # ── Act with live token streaming via queue pump ────────────
        # act_phase runs as a concurrent task; any on_token callbacks from the
        # streaming LLM are forwarded to the SSE consumer in real time.
        token_q: asyncio.Queue = asyncio.Queue()
        streamed_real_tokens = False

        async def _run_act(plan=plan, token_q=token_q) -> None:
            try:
                res = await act_phase(plan, request, on_token=lambda t: token_q.put_nowait(("token", t)), state=state)
            except BaseException as exc:
                token_q.put_nowait(("error", exc))
                raise
            token_q.put_nowait(("done", res))

        runner = asyncio.create_task(_run_act())
        act_result: dict[str, Any] | None = None
        try:
            while True:
                kind, payload = await token_q.get()
                if kind == "token":
                    streamed_real_tokens = True
                    yield {"event": "token", "data": {"text": str(payload)}}
                elif kind == "done":
                    act_result = payload
                    break
                else:  # error — re-raise the original exception from its task
                    await runner
                    return
        finally:
            if not runner.done():
                runner.cancel()

        if act_result is None:
            act_result = {"agent_name": request.agent_name, "action": "error", "confidence": 0.0, "result": {"summary": "Act phase produced no result"}}
        # Ceiling short-circuit (stream path mirrors run_agent_loop).
        try:
            from .state import TERMINATION_REASONS as _TR2
            _ck2 = (act_result.get("result", {}) or {}).get("_ceiling") if isinstance(act_result, dict) else None
            if _ck2 in _TR2:
                _csum = ((act_result.get("result", {}) or {}).get("summary") or f"Run stopped: {_ck2}")
                with contextlib.suppress(Exception):
                    state.terminate("failed", _ck2)
                await save_checkpoint(state)
                yield {"event": "error", "data": {"status": "failed", "result": str(_csum), "termination_reason": _ck2}}
                yield {"event": "done", "data": {"status": "failed", "result": str(_csum), "termination_reason": _ck2}}
                return
        except Exception:
            pass
        state.add_phase(f"act_{iteration}", act_result)
        await save_checkpoint(state)
        yield {"event": "act", "data": {"iteration": iteration, "result": act_result}}

        # Emit tool-level events if act_result contains tool calls info
        tool_calls = act_result.get("tool_calls") or act_result.get("result", {}).get("tool_calls") or []
        for tc in tool_calls:
            tname = tc.get("function", {}).get("name", "unknown") if isinstance(tc.get("function"), dict) else tc.get("tool", "unknown")
            targs = tc.get("function", {}).get("arguments", {}) if isinstance(tc.get("function"), dict) else tc.get("params", {})
            if isinstance(targs, str):
                with contextlib.suppress(Exception):
                    targs = json.loads(targs)
            with contextlib.suppress(Exception):
                tracker.record_tool(f"{tname}:{_fp(targs)}")
            yield {"event": "tool_start", "data": {"tool": tname, "params": targs}}

            # Multi-agent child delegation SSE events (R-07)
            if tname == "spawn_sub_agents":
                tasks_list = targs.get("tasks", []) if isinstance(targs, dict) else []
                for sub_t in tasks_list:
                    if isinstance(sub_t, dict) and sub_t.get("agent_name"):
                        yield {
                            "event": "sub_agent_spawned",
                            "data": {
                                "parent_agent": request.agent_name,
                                "child_agent": sub_t.get("agent_name"),
                                "instruction": sub_t.get("instruction", ""),
                            },
                        }
                        yield {
                            "event": "sub_agent_completed",
                            "data": {
                                "child_agent": sub_t.get("agent_name"),
                                "status": "success",
                            },
                        }
            elif tname == "delegate_to_sub_agent":
                if isinstance(targs, dict) and targs.get("agent_name"):
                    yield {
                        "event": "sub_agent_spawned",
                        "data": {
                            "parent_agent": request.agent_name,
                            "child_agent": targs.get("agent_name"),
                            "instruction": targs.get("instruction", ""),
                        },
                    }
                    yield {
                        "event": "sub_agent_completed",
                        "data": {
                            "child_agent": targs.get("agent_name"),
                            "status": "success",
                        },
                    }

            yield {"event": "tool_result", "data": {"tool": tname, "status": "done"}}
        # If approval gate surfaced a pending approval inside result
        proposals = act_result.get("result", {}).get("proposals") or []
        for p in proposals:
            if p.get("requires_approval"):
                yield {"event": "approval_required", "data": p}

        observe_result = await observe_phase(act_result)
        with contextlib.suppress(Exception):
            tracker.record_observation(observe_result.get("observation", ""))
        state.add_phase(f"observe_{iteration}", observe_result)
        await save_checkpoint(state)
        yield {"event": "observe", "data": {"iteration": iteration, "observation": observe_result}}

        _qa_retry_this = _qa_retry_next
        _qa_retry_next = False
        if not _qa_retry_this and tracker.tool_calls >= 3 and tracker.detect_cycle() == "cycle_detected":
            with contextlib.suppress(Exception):
                state.terminate("failed", "cycle_detected")
            await save_checkpoint(state)
            msg = "Run stopped: repeated action cycle detected with no progress"
            yield {"event": "error", "data": {"status": "failed", "result": msg, "termination_reason": "cycle_detected"}}
            yield {"event": "done", "data": {"status": "failed", "result": msg, "termination_reason": "cycle_detected"}}
            return

        reflect_result = await reflect_phase(request, observe_result, iteration)
        state.add_phase(f"reflect_{iteration}", {"is_satisfied": reflect_result.is_satisfied, "reason": reflect_result.reason})
        await save_checkpoint(state)
        yield {"event": "reflect", "data": {"iteration": iteration, "is_satisfied": reflect_result.is_satisfied, "reason": reflect_result.reason}}

        if reflect_result.is_satisfied:
            # QA Verification Gate: validate schema, PII, harm, and grounding before commit
            from ..agents.qa_agent.handler import QAAgent

            qa_agent = QAAgent()
            qa_res = await qa_agent.validate(act_result, context=plan.get("agent_context"))
            state.add_phase(f"qa_{iteration}", {"decision": qa_res.decision, "issues": qa_res.issues})
            await save_checkpoint(state)
            yield {"event": "qa", "data": {"iteration": iteration, "decision": qa_res.decision, "issues": qa_res.issues}}

            if qa_res.decision == "rejected" and iteration < max_iters - 1:
                logger.warning(f"QA REJECTED stream iteration {iteration}: {qa_res.issues} — retrying with feedback")
                _qa_retry_next = True
                last_qa_issues = list(getattr(qa_res, "issues", []) or [])
                continue

            if qa_res.decision == "rejected":
                with contextlib.suppress(Exception):
                    state.terminate("failed", "qa_failed")
                await save_checkpoint(state)
                yield {"event": "error", "data": {"status": "failed", "result": "Run failed: output did not pass verification"}}
                yield {"event": "done", "data": {"status": "failed", "result": "Run failed: output did not pass verification"}}
                return

            with contextlib.suppress(Exception):
                state.terminate("success", "success")
            improve_resp = await improve_phase(state, request)
            # If the winning iteration already streamed REAL LLM tokens (ReAct path),
            # don't re-emit the full text. Static dispatch has no LLM stream →
            # typewriter-chunk the final answer so clients keep a streaming UX.
            if not streamed_real_tokens:
                final_text = str(improve_resp.final_result or "")
                chunk_size = 40
                for i in range(0, len(final_text), chunk_size):
                    yield {"event": "token", "data": {"text": final_text[i:i+chunk_size]}}
                    # Post-terminal UX emission (run already succeeded): no run
                    # deadline applies, but every sleep goes through the
                    # deadline-aware helper so future budgets cover this path.
                    await _deadline_aware_sleep(0, None)  # allow event loop to flush
            chips = improve_resp.result.get("action_chips", []) if isinstance(improve_resp.result, dict) else []
            yield {"event": "done", "data": {"status": improve_resp.status, "result": improve_resp.final_result, "action_chips": chips}}
            return

    escalated = await escalate_to_user(state)
    try:
        if not state.is_terminal:
            state.terminate("escalated", "max_iterations")
            await save_checkpoint(state)
    except Exception:
        pass
    yield {"event": "error", "data": {"status": escalated.status, "result": escalated.final_result}}
    yield {"event": "done", "data": {"status": escalated.status, "result": escalated.final_result}}


# ── Main Loop ───────────────────────────────────────────────────────

async def run_agent_loop(request: AgentRequest) -> AgentResponse:
    """Safety-wired agent loop (Phase B §3-6, §8, §13-15).

    Guarantees over the legacy counter-only loop:
    - versioned durable state with run identity + provenance manifest
    - resume: terminal states return the stored outcome without re-execution;
      completed side effects (idempotency keys) are never blindly replayed
    - hard per-run budgets (iterations/tools/tokens/cost/duration) even when
      the workspace daily budget is unlimited
    - explicit termination reasons (SUCCESS/FAILURE/NO_PROGRESS/CYCLE/
      TIMEOUT/TOKEN_BUDGET/TOOL_BUDGET/COST_BUDGET/POLICY_STOP/...)
    - structured-validation failures terminate as qa_failed, never success
    - trajectory evaluation persisted post-run (non-blocking)
    """
    from .loop_safety import LoopSafetyTracker
    from .loop_safety import fingerprint as _fp
    from .state import DEFAULT_RUN_BUDGETS

    logger.info(f"START loop: request={request.id}, agent={request.agent_name}")
    state = await load_or_create_state(request.id)
    # LOOP-RESUME-01: resume trust parity with the graph path. A checkpoint
    # owned by another tenant/workspace/agent must never serve, merge, or be
    # overwritten by this run — refuse BEFORE the terminal short-circuit
    # (which would otherwise serve foreign terminal output) and BEFORE the
    # identity adoption below (which would launder foreign state).
    from .state import ForeignCheckpointError, validate_resume_identity

    try:
        validate_resume_identity(
            state,
            tenant_id=getattr(request, "tenant_id", None),
            workspace_id=getattr(request, "workspace_id", None),
            agent_id=getattr(request, "agent_name", None),
        )
    except ForeignCheckpointError as _resume_exc:
        logger.warning(f"REFUSE foreign resume {request.id}: {_resume_exc}")
        return AgentResponse(
            status="failed",
            final_result="Resume refused: checkpoint identity does not match this run",
            termination_reason="policy_stop",
        )
    if request.workspace_id and not state.workspace_id:
        state.workspace_id = str(request.workspace_id)

    # Resume short-circuit: a terminal run must never re-execute side effects.
    if state.is_terminal and state.termination_reason:
        logger.info(f"RESUME terminal run {request.id}: {state.status}/{state.termination_reason} — no re-execution")
        final = "Task completed"
        for i in range(2, -1, -1):
            payload = (state.phases.get(f"observe_{i}", {}) or {}).get("payload", {})
            final = (payload.get("result", {}) or {}).get("summary", final)
            if final != "Task completed":
                break
        return AgentResponse(status=state.status, final_result=final, termination_reason=state.termination_reason)

    # Enterprise StateGraph dynamic execution route (Phase 7 / R-03)
    if getattr(settings, "stategraph_execution_enabled", False):
        try:
            from .execution.graph import state_graph
            from .execution.state import ExecutionState
            graph_state = ExecutionState(
                run_id=str(request.id),
                agent_name=request.agent_name,
                message=request.message,
                workspace_id=str(request.workspace_id) if request.workspace_id else None,
                tenant_id=str(getattr(request, "tenant_id", None)) if getattr(request, "tenant_id", None) else None,
                user_id=str(getattr(request, "user_id", None)) if getattr(request, "user_id", None) else None,
                correlation_id=str(getattr(request, "correlation_id", request.id)),
            )
            final_graph_state = await state_graph.run(graph_state)
            return AgentResponse(
                status=final_graph_state.status,
                final_result=final_graph_state.final_response or final_graph_state.error or "Completed",
                termination_reason="success" if final_graph_state.status == "completed" else final_graph_state.status,
            )
        except Exception as _sg_exc:
            logger.warning(f"StateGraph execution fallback to standard loop: {_sg_exc}")

    # Run identity + budgets (hard per-run ceilings; daily budget is separate).
    state.run_id = state.run_id or request.id
    state.agent_id = request.agent_name or state.agent_id
    # §29: adopt caller correlation (durable so post-restart traces join).
    try:
        _corr = getattr(request, "correlation_id", None)
        if _corr and state.correlation_id in (None, "", request.id, state.run_id):
            state.correlation_id = str(_corr)
    except Exception:
        pass
    try:
        from .card_registry import get_agent_card as _gac
        _c = getattr(request.agent, "card", None) or _gac(request.agent_name or "")
        if _c is not None:
            state.agent_version = getattr(_c, "version", state.agent_version) or state.agent_version
    except Exception:
        pass
    state.goal_fingerprint = _fp(request.message)
    try:
        def _num(name: str, default: float) -> float:
            try:
                val = getattr(settings, name, None)
            except Exception:
                val = None
            if val is None:
                return default
            try:
                return float(val)
            except (TypeError, ValueError):
                return default

        run_budgets = {
            "max_iterations": _num("agent_max_iterations_per_run", 3),
            "max_tool_calls": _num("agent_max_tool_calls_per_run", 12),
            "max_tokens": _num("agent_max_tokens_per_run", 12000),
            "max_cost_usd": _num("agent_max_cost_per_run_usd", 0.50),
            "max_duration_s": _num("agent_max_duration_s", 120.0),
        }
    except Exception:
        run_budgets = dict(DEFAULT_RUN_BUDGETS)
    state.budgets = {**dict(DEFAULT_RUN_BUDGETS), **run_budgets}
    max_iters = max(1, int(state.budgets.get("max_iterations", 3)))

    tracker = LoopSafetyTracker(
        max_iterations=max_iters,
        max_tool_calls=int(state.budgets.get("max_tool_calls", 12)),
        max_tokens=int(state.budgets.get("max_tokens", 12000)),
        max_cost_usd=float(state.budgets.get("max_cost_usd", 0.50)),
        max_duration_s=float(state.budgets.get("max_duration_s", 120.0)),
    )
    # Restore tracker progress on resume (counts survive restarts via phases).
    try:
        _saved = state.phases.get("safety_tracker", {}) or {}
        tracker.tool_calls = int(_saved.get("tool_calls", 0))
        tracker.tokens_used = int(_saved.get("tokens_used", 0))
        tracker.cost_usd = float(_saved.get("cost_usd", 0.0))
        tracker.tool_fingerprints = list(_saved.get("tool_fingerprints", []))
        tracker.observation_fingerprints = list(_saved.get("observation_fingerprints", []))
        tracker.plan_fingerprints = list(_saved.get("plan_fingerprints", []))
    except Exception:
        pass
    start_iter = int(state.iteration or 0)
    if start_iter >= max_iters and not state.is_terminal:
        state.terminate("escalated", "max_iterations")
        await save_checkpoint(state)
        return AgentResponse(status=state.status, final_result="max retries exceeded",
                             termination_reason=state.termination_reason)

    # QA rejections retry the act phase without telling the model what to fix
    # (the retry is a plain loop `continue`). If that retried iteration
    # re-proposes the same action, the repetition is mandated by this loop,
    # not a stuck agent — so cycle/no-progress detection is suspended for
    # exactly that iteration and the run ends with the truthful `qa_failed`
    # reason instead of a misleading `cycle_detected`.
    _qa_retry_next = False
    last_qa_issues: list[str] = []
    for iteration in range(start_iter, max_iters):
        logger.info(f"--- Iteration {iteration + 1}/{max_iters} ---")
        state.iteration = iteration

        # §31 cooperative cancellation: re-read the durable flag so an API
        # cancel (or worker restart observing it) stops the run BEFORE any
        # further consequential step. No new side effects after this point.
        try:
            _fresh = await load_or_create_state(request.id)
            if _fresh.cancel_requested:
                state.cancel_requested = True
                state.cancel_requested_at = _fresh.cancel_requested_at
        except Exception:
            pass
        if state.cancel_requested:
            state.terminate("cancelled", "user_cancel")
            state.add_phase(f"terminated_{iteration}", {"reason": "user_cancel"})
            await save_checkpoint(state)
            logger.info(f"CANCELLED run={request.id} iter={iteration} — no further side effects")
            return AgentResponse(status=state.status,
                                 final_result="Run cancelled by user request",
                                 termination_reason=state.termination_reason)

        # Budget gate before new work (TOKEN/COST/TIMEOUT/TOOL budgets).
        _budget_hit = tracker.check_budgets()
        if _budget_hit in ("tool_budget", "token_budget", "cost_budget", "timeout"):
            state.terminate("failed", _budget_hit)
            state.add_phase(f"terminated_{iteration}", {"reason": _budget_hit, "safety": tracker.snapshot()})
            await save_checkpoint(state)
            return AgentResponse(status=state.status,
                                 final_result=f"Run stopped: {_budget_hit} budget exhausted",
                                 termination_reason=state.termination_reason)

        plan = await plan_phase(request, state)
        plan_fp = tracker.record_plan({"message": plan.get("message", ""), "agent": plan.get("agent_type", "")})
        state.plan_fingerprint = plan_fp
        # Context provenance: retrieval ids + fingerprint persisted (ids, not content).
        try:
            _rag = plan.get("rag_context", {}) or {}
            _ids = ([e.get("id") for e in _rag.get("entities", []) if e.get("id")]
                    + [d.get("id") for d in _rag.get("documents", []) if d.get("id")])
            state.retrieval_ids = _ids[:16]
            tracker.record_retrieval(state.retrieval_ids)
            try:
                from ..services.context_engine import ContextItem as _CI
                from ..services.context_engine import context_fingerprint as _cf
                _items = [_CI(kind="memory", content=e.get("name", ""), provenance=f"ws:{state.workspace_id}:{e.get('id','')}")
                          for e in _rag.get("entities", [])[:8]]
                state.context_fingerprint = _cf(_items) if _items else ""
            except Exception:
                state.context_fingerprint = _fp(state.retrieval_ids)
            # ContextEngine manifest persisted verbatim (ids/fingerprints only).
            try:
                _cm = _rag.get("context_manifest")
                if isinstance(_cm, dict):
                    state.add_phase(f"context_manifest_{iteration}", _cm)
            except Exception:
                pass
            # Prompt manifest: compiler version + prompt version recorded for provenance.
            try:
                from ..services.prompt_compiler import COMPILER_VERSION as _cv
                state.compiler_version = _cv
            except Exception:
                pass
            try:
                from .card_registry import get_agent_card as _gac2
                _c2 = getattr(request.agent, "card", None) or _gac2(request.agent_name or "")
                if _c2 is not None:
                    state.prompt_version = f"card:{getattr(_c2, 'name', '')}@{getattr(_c2, 'version', '')}"
            except Exception:
                pass
        except Exception:
            pass
        state.add_phase(f"plan_{iteration}", plan)
        await save_checkpoint(state)

        if _qa_retry_next and last_qa_issues:
            plan["qa_feedback"] = list(last_qa_issues)
            last_qa_issues = []

        act_result = await act_phase(plan, request, state=state)
        # Ceiling short-circuit: a spend/quota/timeout/tool/token stop carries
        # result._ceiling — terminate with the truthful reason immediately
        # instead of decaying into no_progress/escalated across retries.
        try:
            from .state import TERMINATION_REASONS as _TR
            _ck = (act_result.get("result", {}) or {}).get("_ceiling") if isinstance(act_result, dict) else None
            if _ck in _TR:
                _csummary = ((act_result.get("result", {}) or {}).get("summary") or f"Run stopped: {_ck}")
                state.terminate("failed", _ck)
                state.add_phase(f"terminated_{iteration}", {"reason": _ck})
                await save_checkpoint(state)
                logger.warning(f"CEILING run={request.id} iter={iteration} reason={_ck} — terminating")
                return AgentResponse(status=state.status, final_result=str(_csummary),
                                     termination_reason=state.termination_reason)
        except Exception as _cke:
            logger.debug(f"Ceiling check skipped: {_cke}")
        # Record tool/observation fingerprints for cycle + progress detection.
        try:
            for _tc in (act_result.get("tool_calls") or []):
                _fn = (_tc.get("function", {}) or {})
                tracker.record_tool(f"{_fn.get('name','')}:{_fp(_fn.get('arguments', {}))}")
        except Exception:
            pass
        # Completed side effects enter durable state (resume never replays them blindly).
        try:
            _res = act_result.get("result", {}) if isinstance(act_result, dict) else {}
            for _p in (_res.get("proposals", []) or []):
                if isinstance(_p, dict) and _p.get("idem_key"):
                    state.record_tool_call(str(_p.get("tool", act_result.get("agent_name", ""))), str(_p["idem_key"]), "proposed")
        except Exception:
            pass
        state.add_phase(f"act_{iteration}", act_result)
        await save_checkpoint(state)

        observe_result = await observe_phase(act_result)
        tracker.record_observation(observe_result.get("observation", ""))
        state.record_observation(observe_result.get("observation", ""))
        state.add_phase(f"observe_{iteration}", observe_result)
        await save_checkpoint(state)
        state.add_phase("safety_tracker", {
            "tool_calls": tracker.tool_calls, "tokens_used": tracker.tokens_used,
            "cost_usd": tracker.cost_usd, "tool_fingerprints": tracker.tool_fingerprints[-12:],
            "observation_fingerprints": tracker.observation_fingerprints[-12:],
            "plan_fingerprints": tracker.plan_fingerprints[-12:],
            "unknown_tool_count": tracker.unknown_tool_count,
        })
        await save_checkpoint(state)

        # Cycle + no-progress detection (explicit termination, observable).
        # Suspended on a QA-mandated retry (see _qa_retry_next above).
        _qa_retry_this = _qa_retry_next
        _qa_retry_next = False
        if not _qa_retry_this and tracker.detect_cycle() == "cycle_detected":
            state.terminate("failed", "cycle_detected")
            state.add_phase(f"terminated_{iteration}", {"reason": "cycle_detected", "safety": tracker.snapshot()})
            await save_checkpoint(state)
            logger.warning(f"CYCLE detected run={request.id} iter={iteration} — terminating")
            return AgentResponse(status=state.status,
                                 final_result="Run stopped: repeated action cycle detected with no progress",
                                 termination_reason=state.termination_reason)
        if not _qa_retry_this and tracker.detect_no_progress(len(state.completed_tool_calls)) == "no_progress":
            state.terminate("failed", "no_progress")
            state.add_phase(f"terminated_{iteration}", {"reason": "no_progress", "safety": tracker.snapshot()})
            await save_checkpoint(state)
            logger.warning(f"NO-PROGRESS run={request.id} iter={iteration} — terminating")
            return AgentResponse(status=state.status,
                                 final_result="Run stopped: no progress across iterations",
                                 termination_reason=state.termination_reason)

        # QA Verification Gate: validate schema, PII, harm, and grounding before reflection
        from ..agents.qa_agent.handler import QAAgent

        qa_agent = QAAgent()
        qa_res = await qa_agent.validate(act_result, context=plan.get("agent_context"))
        state.add_phase(f"qa_{iteration}", {"decision": qa_res.decision, "issues": qa_res.issues})
        await save_checkpoint(state)

        if qa_res.decision == "rejected" and iteration < max_iters - 1:
            logger.warning(f"QA REJECTED loop iteration {iteration}: {qa_res.issues} — retrying with feedback")
            _qa_retry_next = True
            last_qa_issues = list(getattr(qa_res, "issues", []) or [])
            continue

        if qa_res.decision == "rejected":
            # Validation failure is explicit — never reported as success.
            state.terminate("failed", "qa_failed")
            state.add_phase(f"terminated_{iteration}", {"reason": "qa_failed", "issues": qa_res.issues})
            await save_checkpoint(state)
            _eval_fail(state, request)
            return AgentResponse(
                status=state.status,
                final_result="Run failed: output did not pass verification",
                termination_reason=state.termination_reason,
                action="error",
                result={"summary": "Run failed: output did not pass verification", "details": qa_res.issues, "proposals": [], "questions": []},
            )

        reflect_result = await reflect_phase(request, observe_result, iteration)
        state.add_phase(f"reflect_{iteration}", {
            "is_satisfied": reflect_result.is_satisfied,
            "reason": reflect_result.reason,
        })
        await save_checkpoint(state)

        if reflect_result.is_satisfied:
            state.terminate("success", "success")
            resp = await improve_phase(state, request)
            await save_checkpoint(state)
            _eval_ok(state, request, resp)
            resp.termination_reason = state.termination_reason
            await _broadcast_ws(request.workspace_id, "AGENT_COMPLETE", {
                "agent": request.agent_name,
                "status": "success",
                "action": resp.action,
                "summary": resp.result.get("summary") if isinstance(resp.result, dict) else str(resp.result)[:200],
            })
            return resp

    state.terminate("escalated", "max_iterations")
    await save_checkpoint(state)
    escalated_resp = await escalate_to_user(state)
    await _broadcast_ws(request.workspace_id, "AGENT_COMPLETE", {
        "agent": request.agent_name,
        "status": "escalated",
        "action": escalated_resp.action,
        "summary": escalated_resp.final_result[:200] if isinstance(escalated_resp.final_result, str) else None,
    })
    return escalated_resp


def _record_run_metrics(state, request) -> None:
    """Record per-run trajectory metrics (Loop 2: pipeline now feeds the collector).

    Expected tools come from the agent's declared static tool list
    (`request.agent.tools`, the static-dispatch contract); predicted tools,
    errors, and hallucination counts come from durable run state. All reads
    are defensive — metrics must never break a run. Failures are debug-logged.
    """
    try:
        from ..services.trajectory_metrics import record_trajectory

        recs = getattr(state, "completed_tool_calls", None) or []
        predicted = [
            str(r.get("tool")) for r in recs
            if isinstance(r, dict) and r.get("tool")
        ]
        errors = sum(
            1 for r in recs
            if isinstance(r, dict)
            and str(r.get("status", "error")) not in ("success", "proposed", "skipped")
        )
        try:
            phases = getattr(state, "phases", None) or {}
            safety = phases.get("safety_tracker", {}) or {}
            hallucinations = int(safety.get("unknown_tool_count", 0) or 0)
        except Exception:
            hallucinations = 0
        expected = None
        try:
            tools = getattr(getattr(request, "agent", None), "tools", None) or []
            names = [getattr(t, "name", None) or (t.get("name") if isinstance(t, dict) else None) for t in tools]
            names = [str(n) for n in names if n]
            expected = names or None
        except Exception:
            expected = None
        try:
            spent = getattr(state, "spent", None) or {}
            cost = float(spent.get("cost_usd", 0.0) or 0.0)
            latency_ms = float(spent.get("elapsed_s", 0.0) or 0.0) * 1000.0
        except Exception:
            cost, latency_ms = 0.0, 0.0
        try:
            steps = int(getattr(state, "iteration", 0) or 0) + 1
        except Exception:
            steps = 0
        record_trajectory(
            str(getattr(state, "run_id", None) or getattr(request, "id", "unknown")),
            str(getattr(state, "agent_id", None) or getattr(request, "agent_name", "") or ""),
            steps=steps,
            tool_calls=len(predicted),
            tool_errors=errors,
            hallucinations=hallucinations,
            cost_usd=cost,
            latency_ms=latency_ms,
            predicted_tools=predicted,
            expected_tools=expected,
        )
    except Exception as exc:
        logger.debug(f"Run metrics skipped: {exc}")


def _eval_ok(state, request, resp=None) -> None:
    """Persist trajectory evaluation post-run (non-blocking, Phase B §15)."""
    _record_run_metrics(state, request)
    try:
        from ..services.trajectory_eval import evaluate_trajectory
        result = evaluate_trajectory(state.to_dict())
        state.add_phase("trajectory_eval", result)
        import asyncio as _aio
        try:
            loop = _aio.get_running_loop()
            task = loop.create_task(_save_eval_phase(state))
            _BACKGROUND_TASKS.add(task)
            task.add_done_callback(_BACKGROUND_TASKS.discard)
        except RuntimeError:
            pass
    except Exception as exc:
        logger.debug(f"Trajectory eval skipped: {exc}")


async def _save_eval_phase(state) -> None:
    """Best-effort eval persistence that survives CAS races (CAS-DEAD-01).

    The terminal save normally wins the race; on conflict, reload truth,
    re-apply ONLY the eval phase (never clobbering terminal/cancel via the
    merge in save_checkpoint), and save once more. Swallowed after that:
    eval is observability, not run truth.
    """
    from .state import ConcurrentUpdateError, load_or_create_state, save_checkpoint

    try:
        await save_checkpoint(state)
    except ConcurrentUpdateError:
        try:
            eval_phase = (state.phases or {}).get("trajectory_eval")
            fresh = await load_or_create_state(
                state.request_id, workspace_id=getattr(state, "workspace_id", None)
            )
            if eval_phase is not None:
                fresh.add_phase("trajectory_eval", eval_phase)
            await save_checkpoint(fresh)
        except Exception as exc:
            logger.debug(f"Trajectory eval conflict-retry skipped: {exc}")
    except Exception as exc:
        logger.debug(f"Trajectory eval save skipped: {exc}")


def _eval_fail(state, request) -> None:
    _record_run_metrics(state, request)
    try:
        from ..services.trajectory_eval import evaluate_trajectory
        result = evaluate_trajectory(state.to_dict())
        state.add_phase("trajectory_eval", result)
    except Exception as exc:
        logger.debug(f"Trajectory eval skipped: {exc}")
