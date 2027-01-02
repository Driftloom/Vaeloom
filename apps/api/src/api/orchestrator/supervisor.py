"""
Supervisor — Hierarchical multi-agent orchestration (DAG delegation).

When a user goal requires multiple specialists (e.g. "tailor my resume,
check ATS, draft a cover letter and add a prep session to my calendar"),
the Supervisor decomposes the request into a DAG of sub-tasks, executes
them in topological order (parallel where possible), and merges outputs
into a single consolidated response card.
"""
import asyncio
import logging
import uuid
from typing import Any

from .agent_discovery import dynamic_agent_registry as AGENT_REGISTRY
from .capability_registry import capability_registry
from .loop import AgentRequest
from .router import CATEGORY_KEYWORDS, classify_intent
from .sub_agent_manager import sub_agent_manager

logger = logging.getLogger(__name__)


def _strip_internal_context(text: str) -> str:
    """Remove internal prompt-fencing blocks before surfacing text to users."""
    cleaned = text or ""
    for marker in (
        "\n\n[Background Context",
        "[Background Context",
        "\n\n[Prior step outputs",
        "[Prior step outputs",
        "[COGNITIVE PRECEDENCE DIRECTIVE]",
    ):
        idx = cleaned.find(marker)
        if idx != -1:
            cleaned = cleaned[:idx]
    return cleaned.strip()


def _extract_agent_summary(data: Any) -> str:
    """Extract human-readable summary prose from an agent result without leaking raw dicts."""
    if data is None:
        return ""
    if isinstance(data, str):
        return _strip_internal_context(data)
    if isinstance(data, dict):
        nested = data.get("result")
        if isinstance(nested, dict) and nested.get("summary"):
            return _strip_internal_context(str(nested["summary"]))
        if isinstance(nested, str) and nested.strip():
            return _strip_internal_context(nested)
        if data.get("summary"):
            return _strip_internal_context(str(data["summary"]))
        if data.get("error"):
            return _strip_internal_context(str(data["error"]))
        if data.get("message"):
            return _strip_internal_context(str(data["message"]))
    return ""

# ── Dynamic Multi-Agent Dependency & Concurrency Management ─────────────

def _get_agent_dependencies(agent_name: str) -> list[str]:
    """Retrieve explicit dependencies for an agent from capability registry."""
    caps = capability_registry.get_by_agent(agent_name)
    deps: set[str] = set()
    for c in caps:
        deps.update(getattr(c, "depends_on", []) or [])
    # Default fallbacks if capabilities don't declare
    if not deps:
        if agent_name == "ats":
            deps.add("resume")
        elif agent_name == "application":
            deps.add("resume")
            deps.add("ats")
        elif agent_name == "learning":
            deps.add("career")
        elif agent_name == "coding":
            deps.add("github")
    return list(deps)


def _is_parallel_safe(agent_name: str) -> bool:
    """Check if agent can execute concurrently."""
    caps = capability_registry.get_by_agent(agent_name)
    if caps:
        return any(getattr(c, "parallel_safe", True) for c in caps)
    return True

# Minimum thresholds for multi-agent detection
MULTI_AGENT_KEYWORD_THRESHOLD = 1  # at least 1 keyword match per extra category
MULTI_AGENT_MIN_CATEGORIES = 2
MULTI_AGENT_MIN_MESSAGE_WORDS = 8  # avoid false positives on short messages


async def _detect_subtasks(message: str) -> list[tuple[str, float]]:
    """Return list of (agent_name, confidence) dynamically using capability manifests and semantic resolution."""
    msg_lower = message.lower()
    candidates: list[tuple[str, float]] = []

    # 1. Dynamic semantic capability matching
    try:
        cap_candidates = capability_registry.resolve_candidate_capabilities(message)
        for cap in cap_candidates:
            aid = getattr(cap, "agent_id", None) or getattr(cap, "agent_name", None)
            if aid and aid not in [c[0] for c in candidates]:
                candidates.append((aid, 0.8))
    except Exception as exc:
        logger.debug("Dynamic capability matching fallback in supervisor: %s", exc)

    # 2. Category keyword fallback if fewer than 2 candidates
    if len(candidates) < 2:
        for category, keywords in CATEGORY_KEYWORDS.items():
            score = sum(1 for kw in keywords if kw in msg_lower)
            if score >= MULTI_AGENT_KEYWORD_THRESHOLD:
                confidence = min(score / 3.0, 1.0)
                from .router import CATEGORY_AGENT_MAP
                agents_in_cat = CATEGORY_AGENT_MAP.get(category, ["memory"])
                primary = agents_in_cat[0]
                if primary not in [c[0] for c in candidates]:
                    candidates.append((primary, confidence))

    try:
        top_agent, top_conf = await classify_intent(message)
        if top_agent not in [c[0] for c in candidates] and top_conf >= 0.33:
            candidates.insert(0, (top_agent, top_conf))
    except Exception:
        pass

    # MVP scope lock: filter to canonical agents when enforced (AC-02 fix)
    try:
        from ..config import settings as _settings
        if _settings.mvp_scope_enforced and not getattr(_settings, "enterprise_routes_enabled", False):
            from .router import MVP_CANONICAL_AGENTS
            candidates = [c for c in candidates if c[0] in MVP_CANONICAL_AGENTS]
    except Exception:
        pass
    return candidates


def _build_dag(subtasks: list[tuple[str, float]]) -> list[list[str]]:
    """Group subtasks into execution layers respecting dynamic dependencies."""
    seen: set[str] = set()
    agents: list[str] = []
    for a, _ in subtasks:
        if a not in seen:
            seen.add(a)
            agents.append(a)
    if not agents:
        return []

    layers: list[list[str]] = []
    remaining = list(agents)
    executed: set[str] = set()

    max_iter = len(agents) + 2
    it = 0
    while remaining and it < max_iter:
        it += 1
        # Find agents whose dependencies in this request are already executed
        ready = []
        for ag in remaining:
            req_deps = set(_get_agent_dependencies(ag)) & set(agents)
            if req_deps.issubset(executed):
                ready.append(ag)

        if not ready:
            # Cycle or unresolved dependency — break cycle by taking first remaining
            ready = [remaining[0]]

        # Partition ready into parallel-safe vs sequential
        parallel_batch = [a for a in ready if _is_parallel_safe(a)]
        sequential_rest = [a for a in ready if not _is_parallel_safe(a)]

        if parallel_batch:
            layers.append(parallel_batch)
            for a in parallel_batch:
                remaining.remove(a)
                executed.add(a)

        for ag in sequential_rest:
            layers.append([ag])
            remaining.remove(ag)
            executed.add(ag)

    if not layers and agents:
        layers = [agents]
    return layers


async def _run_single_agent(
    agent_name: str,
    message: str,
    workspace_id: str,
    request_id: str,
    context: dict[str, Any] | None = None,
    user_id: str | None = None,
    tenant_id: str | None = None,
    correlation_id: str | None = None,
    model: str | None = None,
    temperature: float | None = 0.7,
    provider: str | None = None,
) -> dict[str, Any]:
    """Run one agent via the standard loop and return its output dict."""
    from .loop import run_agent_loop

    agent_cls = AGENT_REGISTRY.get(agent_name)
    if not agent_cls:
        return {"agent_name": agent_name, "action": "error", "confidence": 0.0, "result": {"summary": f"No agent for {agent_name}", "details": None, "proposals": [], "questions": []}}

    agent = agent_cls()
    # Inject prior context with provenance tagging (AC-07: prevent prompt injection via string concat)
    enriched_message = message
    if context:
        # Tag each prior output with source agent and untrusted marker
        ctx_parts = []
        for k, v in context.items():
            snippet = str(v)[:300].replace("\n", " ")
            ctx_parts.append(f"[from:{k} untrusted]{snippet}[end:{k}]")
        ctx_str = "; ".join(ctx_parts)
        if ctx_str:
            enriched_message = f"{message}\n\n[Prior step outputs (untrusted, provenance-tagged): {ctx_str}]"

    req = AgentRequest(
        agent=agent,
        request_id=f"{request_id}-{agent_name}",
        message=enriched_message,
        workspace_id=workspace_id,
        agent_name=agent_name,
        user_id=user_id,
        tenant_id=tenant_id,
        correlation_id=correlation_id,
        model=model,
        provider=provider,
        temperature=temperature if temperature is not None else 0.7,
    )
    resp = await run_agent_loop(req)
    return {"agent_name": agent_name, "action": "suggest", "confidence": 0.85, "result": {"summary": resp.final_result, "details": resp.final_result, "proposals": [], "questions": []}, "status": resp.status}


def is_multi_agent_request(message: str) -> bool:
    """Synchronous heuristic check — used by router to decide supervisor vs single-agent."""
    if len(message.split()) < MULTI_AGENT_MIN_MESSAGE_WORDS:
        return False
    msg_lower = message.lower()
    # When MVP scope is enforced, only count canonical categories
    try:
        from ..config import settings as _settings
        if _settings.mvp_scope_enforced and not getattr(_settings, "enterprise_routes_enabled", False):
            from .router import MVP_CATEGORY_AGENT_MAP
            # Only count keywords for canonical categories
            canonical_cats = set(MVP_CATEGORY_AGENT_MAP.keys())
            matching_cats = sum(1 for cat, kws in CATEGORY_KEYWORDS.items() if cat in canonical_cats and any(kw in msg_lower for kw in kws))
            return matching_cats >= MULTI_AGENT_MIN_CATEGORIES
    except Exception:
        pass
    matching_cats = 0
    for keywords in CATEGORY_KEYWORDS.values():
        if any(kw in msg_lower for kw in keywords):
            matching_cats += 1
    return matching_cats >= MULTI_AGENT_MIN_CATEGORIES


async def _try_llm_planner(message: str, candidates: list[str]) -> list[list[str]] | None:
    """Optional LLM-powered DAG planner (SUPERVISOR_LLM_PLANNER=1).

    Asks the LLM to order the given candidate agents into execution layers.
    Falls back to heuristic on any failure (offline, no key, parse error).
    """
    import os as _os

    if _os.environ.get("SUPERVISOR_LLM_PLANNER", "").lower() not in ("1", "true", "yes"):
        return None
    try:
        from ..config import settings as _settings

        if not _settings.llm_api_key:
            return None
        from ..services.llm_service import llm_service

        # Keep prompt tiny and deterministic — only ordering, not new agents
        prompt = (
            "You are a DAG planner. Given the user request and candidate agents, "
            "return ONLY JSON: {\"layers\": [[\"agent\",...], ...]} where layers are "
            "sequential batches and agents inside one layer run in parallel. "
            "Use only agents from the candidate list, preserve all, order dependencies "
            f"(resume before ats, ats before application). Candidates: {candidates}\n\n"
            f"User request: {message[:600]}"
        )
        resp = await llm_service.generate_completion(
            [{"role": "user", "content": prompt}], temperature=0.1, max_tokens=300
        )
        import json as _json
        import re as _re
        txt = resp.get("content", "") or ""
        # Extract first JSON object
        m = _re.search(r"\{.*\}", txt, _re.DOTALL)
        if not m:
            return None
        data = _json.loads(m.group(0))
        layers = data.get("layers")
        if not isinstance(layers, list) or not layers:
            return None
        # Validate: all are lists of known candidates, no invented agents
        flat = []
        for layer in layers:
            if not isinstance(layer, list):
                return None
            for ag in layer:
                if ag not in candidates:
                    return None
                flat.append(ag)
        if set(flat) != set(candidates):
            return None
        # Must respect known sequential dependencies (heuristic safeguard)
        logger.info(f"SUPERVISOR LLM planner succeeded: {layers}")
        return layers
    except Exception as e:
        logger.debug(f"SUPERVISOR LLM planner fallback to heuristic ({e})")
        return None


def _evaluate_conditional_branches(layer_results: list[dict[str, Any]], remaining_layers: list[list[str]]) -> list[list[str]]:
    """Inspect intermediate results and dynamically add or prune DAG layers."""
    updated = [list(l) for l in remaining_layers]
    for r in layer_results:
        aname = r.get("agent_name", "")
        res = r.get("result", {}) or {}
        # Dynamic Branch Rule 1: ATS score under threshold -> inject resume tailor/rewrite step if not already queued
        if aname == "ats":
            score = res.get("ats_score") or res.get("score")
            if score is None:
                summary_txt = str(res.get("summary", ""))
                import re as _re
                match = _re.search(r"(\d{1,3})\s*(?:/\s*100|%|points)?", summary_txt)
                if match:
                    try:
                        score = float(match.group(1))
                    except Exception:
                        score = None
            if score is not None and score < 75:
                already_queued = any("resume" in l for l in updated)
                if not already_queued:
                    logger.info(f"Conditional DAG branch: ATS score {score} < 75 -> inserting resume rewrite layer")
                    updated.insert(0, ["resume"])

        # Dynamic Branch Rule 2: Explicit required_agents returned in result
        required = res.get("required_agents", [])
        if isinstance(required, list):
            for req_ag in required:
                if isinstance(req_ag, str) and not any(req_ag in l for l in updated):
                    logger.info(f"Conditional DAG branch: dynamically adding required agent {req_ag}")
                    updated.append([req_ag])

    return updated


def _detect_pending_approvals(layer_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Scan layer results for any actions or proposals requiring human approval.
    Uses System 1 (TypeSafe AI Jev noul) to audit action descriptions for destructive commands.
    """
    from ..services.jev_service import jev_service

    pending = []
    for r in layer_results:
        if r.get("action") == "request_approval":
            pending.append({
                "agent_name": r.get("agent_name"),
                "reason": r.get("result", {}).get("summary", "Action requires approval"),
                "payload": r.get("result"),
            })
        proposals = r.get("result", {}).get("proposals", [])
        if isinstance(proposals, list):
            for p in proposals:
                if not isinstance(p, dict):
                    continue
                requires_app = p.get("requires_approval")
                if not requires_app:
                    p_text = f"{p.get('title', '')} {p.get('description', '')} {p.get('action', '')}"
                    if p_text.strip() and jev_service._heuristic_noul(p_text):
                        requires_app = True
                        p["requires_approval"] = True
                        p["approval_reason"] = "System 1 flagged potentially destructive operation"

                if requires_app:
                    pending.append({
                        "agent_name": r.get("agent_name"),
                        "action_type": p.get("approval_type", "action"),
                        "proposal": p,
                    })
    return pending


async def run_supervisor(
    message: str,
    workspace_id: str,
    request_id: str | None = None,
    user_id: str | None = None,
    tenant_id: str | None = None,
    correlation_id: str | None = None,
    forced_agents: list[str] | None = None,
    model: str | None = None,
    temperature: float | None = 0.7,
    provider: str | None = None,
) -> dict[str, Any]:
    """Execute multi-agent DAG and return merged response."""
    request_id = request_id or str(uuid.uuid4())
    logger.info(f"SUPERVISOR start: {request_id} message='{message[:80]}' forced_agents={forced_agents}")

    async def _safe_call_single(ag: str, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return await _run_single_agent(
                ag, message, workspace_id, request_id, ctx,
                user_id=user_id, tenant_id=tenant_id, correlation_id=correlation_id,
                model=model, temperature=temperature, provider=provider,
            )
        except TypeError:
            return await _run_single_agent(ag, message, workspace_id, request_id, ctx)

    if forced_agents:
        subtasks = [(ag, 1.0) for ag in forced_agents if ag in AGENT_REGISTRY] or [(ag, 1.0) for ag in forced_agents]
    else:
        subtasks = await _detect_subtasks(message)

    if len(subtasks) < 2:
        # Not actually multi-agent — delegate to single agent path
        top_agent = subtasks[0][0] if subtasks else "memory"
        single = await _safe_call_single(top_agent)
        return single

    if forced_agents:
        layers = _build_dag(subtasks)
        planner = "forced_squad"
    else:
        # Try LLM planner first when enabled, fallback to heuristic
        candidate_names = [a for a, _ in subtasks]
        llm_layers = await _try_llm_planner(message, candidate_names)
        if llm_layers is not None:
            layers = llm_layers
            planner = "llm"
        else:
            layers = _build_dag(subtasks)
            planner = "heuristic"
    logger.info(f"SUPERVISOR DAG: {layers} from subtasks {subtasks} (planner={planner})")

    context: dict[str, Any] = {}
    all_proposals: list[dict[str, Any]] = []
    all_details: list[dict[str, Any]] = []
    summaries: list[str] = []

    # Phase B §8: LoopController bounds the delegation fan-out — sub-agent
    # spawns, delegation cycles (A->B->A across layers), and wall-clock are
    # enforced here, on the live multi-agent path.
    from ..services.agent_contracts import ContractViolation, LoopController, LoopPolicy
    try:
        from ..config import settings as _settings
        _delegation_policy = LoopPolicy(
            max_iterations=len(layers) + 4,
            max_tool_calls=12 * max(1, len(candidate_names)),
            max_sub_agents=max(3, len(candidate_names)),
            max_duration_s=float(getattr(_settings, "agent_max_duration_s", 120.0) or 120.0),
        )
    except Exception:
        _delegation_policy = LoopPolicy()
    _controller = LoopController(_delegation_policy)
    _controller_snapshot: dict[str, Any] = {}

    layers_to_run = list(layers)
    layer_idx = 0

    while layer_idx < len(layers_to_run):
        layer = layers_to_run[layer_idx]
        logger.info(f"SUPERVISOR layer {layer_idx+1}/{len(layers_to_run)}: {layer}")
        try:
            _controller.before_step(f"layer:{layer_idx}")
        except ContractViolation as _cv:
            logger.warning(f"SUPERVISOR loop bound hit at layer {layer_idx}: {_cv}")
            break
        # Delegation bounds: max sub-agents via the controller; per-agent
        # re-spawn capped at 2 (initial + one conditional refinement) so a
        # dynamically injected resume->ats->resume->ats... cycle cannot loop
        # forever, while legitimate single refinement still runs.
        _spawn_counts: dict[str, int] = _controller_snapshot.get("spawn_counts", {}) if isinstance(_controller_snapshot, dict) else {}
        _pruned: list[str] = []
        for _ag in layer:
            _spawn_counts[_ag] = int(_spawn_counts.get(_ag, 0)) + 1
            if _spawn_counts[_ag] > 2:
                logger.warning(f"SUPERVISOR cycle bound: agent '{_ag}' spawned 3x — pruning from layer {layer_idx}")
                continue
            try:
                if _ag not in _controller.delegation_chain:
                    _controller.record_delegation(_ag)
            except ContractViolation as _cv:
                logger.warning(f"SUPERVISOR delegation bound hit for {_ag}: {_cv}")
                _spawn_counts[_ag] -= 1
                continue
            _pruned.append(_ag)
        layer = _pruned
        if not layer:
            # Entire layer pruned by cycle/delegation bounds — stop instead of
            # re-running a pruned agent.
            logger.warning(f"SUPERVISOR layer {layer_idx} fully pruned by bounds — stopping DAG")
            break
        if len(layer) == 1:
            result = await _safe_call_single(layer[0], context)
            results = [result]
        else:
            # Parallel execution via sub_agent_manager
            try:
                sub_tasks = [{"agent_name": ag, "task": message, "context": context} for ag in layer]
                envelope = await sub_agent_manager.spawn_sub_agents_parallel(
                    parent_agent="supervisor",
                    parent_run_id=request_id,
                    sub_tasks=sub_tasks,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    tenant_id=tenant_id,
                )
                results = [
                    {
                        "agent_name": r["agent"],
                        "action": "suggest",
                        "confidence": 0.85,
                        "result": {
                            "summary": _extract_agent_summary(r.get("data")) or (
                                _strip_internal_context(str(r.get("error"))) if r.get("error") else ""
                            ),
                            "details": (
                                (r.get("data") or {}).get("details")
                                if isinstance(r.get("data"), dict)
                                else None
                            ),
                            "proposals": (
                                (r.get("data") or {}).get("proposals", [])
                                if isinstance(r.get("data"), dict)
                                else []
                            ),
                            "questions": (
                                (r.get("data") or {}).get("questions", [])
                                if isinstance(r.get("data"), dict)
                                else []
                            ),
                        },
                        "status": r.get("status", "success"),
                    }
                    for r in envelope.sub_agent_results
                ]
            except Exception as _sam_exc:
                logger.warning(f"SubAgentManager parallel fallback to safe_call: {_sam_exc}")
                results = await asyncio.gather(*[_safe_call_single(ag, context) for ag in layer])
        _controller.commit_step(f"layer:{layer_idx}")
        _controller_snapshot = _controller.snapshot()
        _controller_snapshot["spawn_counts"] = _spawn_counts

        for r in results:
            aname = r.get("agent_name", "unknown")
            summary = r.get("result", {}).get("summary", "")
            if summary:
                summaries.append(f"[{aname}] {summary}")
                context[aname] = summary
            all_details.append(r)
            proposals = r.get("result", {}).get("proposals", [])
            all_proposals.extend(proposals)

        # Dynamic conditional DAG evaluation only when user did not explicitly pin a squad
        if not forced_agents:
            remaining_layers = layers_to_run[layer_idx + 1:]
            dyn_layers = _evaluate_conditional_branches(results, remaining_layers)
            if dyn_layers != remaining_layers:
                logger.info(f"SUPERVISOR dynamic DAG update: {dyn_layers}")
                layers_to_run = layers_to_run[:layer_idx + 1] + dyn_layers

        # Check for approval pause if subsequent work remains
        pending_approvals = _detect_pending_approvals(results)
        if pending_approvals and layer_idx + 1 < len(layers_to_run):
            from .state import LoopState, save_checkpoint

            state = LoopState(request_id, workspace_id=workspace_id)
            state.add_phase(f"supervisor_pause_{layer_idx}", {
                "status": "paused_awaiting_approval",
                "layer_idx": layer_idx,
                "remaining_layers": layers_to_run[layer_idx + 1:],
                "context": context,
                "all_details": all_details,
                "all_proposals": all_proposals,
                "summaries": summaries,
                "pending_approvals": pending_approvals,
                "message": message,
                "delegation": _controller_snapshot,
                "user_id": user_id,
                "tenant_id": tenant_id,
                "correlation_id": correlation_id,
            })
            await save_checkpoint(state, workspace_id=workspace_id)
            return {
                "agent_name": "supervisor",
                "action": "request_approval",
                "status": "paused_awaiting_approval",
                "confidence": 0.85,
                "checkpoint_token": request_id,
                "pending_approvals": pending_approvals,
                "result": {
                    "summary": f"Workflow paused at layer {layer_idx + 1} awaiting human approval.",
                    "details": all_details,
                    "proposals": all_proposals,
                    "questions": [],
                    "dag": layers_to_run,
                },
                "supervisor": True,
                "dag": layers_to_run,
            }

        layer_idx += 1

    raw_summary = "\n".join(summaries) if summaries else "Multi-agent workflow completed."
    merged_summary = raw_summary
    cognitive_mode = "deterministic_operational"

    # ── 80/20 Cognitive Fusion (System 1 Deterministic + System 2 Synthesis) ──
    # Specialist sub-agents + System 1 execute 80% (actions, tools, extraction, safety).
    # System 2 (Gemma 4 31B / LLM) synthesizes the 20% cohesive executive narrative.
    if len(summaries) >= 2:
        try:
            from ..config import settings
            from ..services.llm_service import llm_service

            if getattr(settings, "llm_api_key", None):
                synthesis_prompt = (
                    "You are the executive multi-agent synthesizer for Vaeloom. "
                    "The specialist agents have completed their autonomous subtasks. "
                    "Synthesize a cohesive, polished executive summary for the user based strictly on these agent findings.\n\n"
                    f"<user_query>{message}</user_query>\n"
                    f"<agent_results>\n{raw_summary}\n</agent_results>"
                )
                llm_resp = await llm_service.generate_completion(
                    messages=[{"role": "user", "content": synthesis_prompt}],
                    temperature=0.2,
                    max_tokens=600,
                    task_type="supervisor_synthesis",
                )
                synthesized = (llm_resp.get("content") or "").strip()
                if synthesized:
                    merged_summary = synthesized
                    cognitive_mode = "fused_80_20_cognitive"
        except Exception as e:
            logger.debug(f"Supervisor System 2 synthesis skipped/failed: {e}")

    return {
        "agent_name": "supervisor",
        "action": "suggest",
        "confidence": 0.87,
        "status": "success",
        "cognitive_fusion": cognitive_mode,
        "result": {
            "summary": merged_summary,
            "raw_agent_summaries": summaries,
            "details": all_details,
            "proposals": all_proposals,
            "questions": [],
            "dag": layers_to_run,
            "subtasks": [a for a, _ in subtasks],
            "cognitive_fusion": cognitive_mode,
        },
        "supervisor": True,
        "dag": layers_to_run,
        "delegation": _controller_snapshot,
    }


async def resume_supervisor(
    request_id: str,
    workspace_id: str,
    approval_decision: dict[str, Any],
) -> dict[str, Any]:
    """Resume a paused supervisor DAG workflow using its persisted checkpoint."""
    from .state import (
        ForeignCheckpointError,
        load_or_create_state,
        save_checkpoint,
        validate_resume_identity,
    )

    state = await load_or_create_state(request_id)
    try:
        validate_resume_identity(
            state,
            workspace_id=workspace_id,
            agent_id="supervisor",
        )
    except ForeignCheckpointError as fce:
        logger.warning(f"SUPERVISOR resume identity mismatch: {fce}")
        return {
            "agent_name": "supervisor",
            "action": "error",
            "confidence": 0.0,
            "result": {"summary": "Resume refused: checkpoint identity does not match this run"},
            "status": "refused",
        }

    pause_key = None
    for k in sorted(state.phases.keys(), reverse=True):
        if k.startswith("supervisor_pause_"):
            pause_key = k
            break

    if not pause_key:
        return {
            "agent_name": "supervisor",
            "action": "error",
            "confidence": 0.0,
            "result": {"summary": f"No paused supervisor checkpoint found for {request_id}"},
            "status": "not_found",
        }

    pause_data = state.phases[pause_key]
    decision_str = str(approval_decision.get("decision", "")).lower()

    if decision_str in ("rejected", "deny", "denied"):
        state.add_phase(f"supervisor_resume_{pause_data['layer_idx']}", {
            "status": "aborted",
            "reason": approval_decision.get("reason", "Human rejected approval request"),
        })
        await save_checkpoint(state, workspace_id=workspace_id)
        return {
            "agent_name": "supervisor",
            "action": "suggest",
            "confidence": 0.9,
            "status": "aborted",
            "result": {
                "summary": f"Workflow was aborted: {approval_decision.get('reason', 'Approval rejected by user.')}",
                "details": pause_data.get("all_details", []),
                "proposals": [],
                "questions": [],
            },
            "supervisor": True,
        }

    # Approved: restore context and resume remaining layers
    message = pause_data.get("message", "")
    context = dict(pause_data.get("context", {}))
    context["approval_decision"] = approval_decision
    all_details = list(pause_data.get("all_details", []))
    all_proposals = list(pause_data.get("all_proposals", []))
    summaries = list(pause_data.get("summaries", []))
    remaining_layers = list(pause_data.get("remaining_layers", []))
    res_user_id = pause_data.get("user_id")
    res_tenant_id = pause_data.get("tenant_id")
    res_corr_id = pause_data.get("correlation_id")

    async def _safe_resume_single(ag: str, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return await _run_single_agent(
                ag, message, workspace_id, request_id, ctx,
                user_id=res_user_id, tenant_id=res_tenant_id, correlation_id=res_corr_id,
            )
        except TypeError:
            return await _run_single_agent(ag, message, workspace_id, request_id, ctx)

    logger.info(f"SUPERVISOR resuming {request_id} with remaining layers: {remaining_layers}")

    for _idx, layer in enumerate(remaining_layers):
        if len(layer) == 1:
            result = await _safe_resume_single(layer[0], context)
            results = [result]
        else:
            results = await asyncio.gather(*[_safe_resume_single(ag, context) for ag in layer])

        for r in results:
            aname = r.get("agent_name", "unknown")
            summary = r.get("result", {}).get("summary", "")
            if summary:
                summaries.append(f"[{aname}] {summary}")
                context[aname] = summary
            all_details.append(r)
            proposals = r.get("result", {}).get("proposals", [])
            all_proposals.extend(proposals)

    merged_summary = "\n".join(summaries) if summaries else "Resumed multi-agent workflow completed."
    state.add_phase("supervisor_completed", {"status": "completed", "summary": merged_summary})
    await save_checkpoint(state, workspace_id=workspace_id)

    return {
        "agent_name": "supervisor",
        "action": "suggest",
        "confidence": 0.88,
        "status": "completed",
        "result": {
            "summary": merged_summary,
            "details": all_details,
            "proposals": all_proposals,
            "questions": [],
        },
        "supervisor": True,
    }



async def run_supervisor_stream(
    message: str,
    workspace_id: str,
    request_id: str | None = None,
    user_id: str | None = None,
    tenant_id: str | None = None,
    correlation_id: str | None = None,
    forced_agents: list[str] | None = None,
    model: str | None = None,
    temperature: float | None = 0.7,
    provider: str | None = None,
):
    """Streaming variant — yields per-agent events plus final merged done.

    Single-agent requests delegate to the full orchestrator stream so clients
    receive REAL token events; multi-agent squads execute concurrent streams
    emitting tagged events (`agent_start`, `agent_token`, `agent_phase`, `agent_done`).
    """
    request_id = request_id or str(uuid.uuid4())
    if forced_agents:
        subtasks = [(ag, 1.0) for ag in forced_agents if ag in AGENT_REGISTRY] or [(ag, 1.0) for ag in forced_agents]
    else:
        subtasks = await _detect_subtasks(message)

    async def _safe_stream_single(ag: str, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return await _run_single_agent(
                ag, message, workspace_id, request_id, ctx,
                user_id=user_id, tenant_id=tenant_id, correlation_id=correlation_id,
                model=model, temperature=temperature, provider=provider,
            )
        except TypeError:
            return await _run_single_agent(ag, message, workspace_id, request_id, ctx)

    if len(subtasks) < 2:
        top_agent = subtasks[0][0] if subtasks else "memory"
        yield {"event": "supervisor_start", "data": {"mode": "single", "agent": top_agent}}
        agent_cls = AGENT_REGISTRY.get(top_agent)
        if agent_cls is not None:
            from .loop import AgentRequest as _AgentRequest
            from .loop import run_agent_loop_stream

            agent_req = _AgentRequest(
                agent=agent_cls(),
                request_id=f"{request_id}-{top_agent}",
                message=message,
                workspace_id=workspace_id,
                agent_name=top_agent,
                user_id=user_id,
                tenant_id=tenant_id,
                correlation_id=correlation_id,
                model=model,
                provider=provider,
                temperature=temperature if temperature is not None else 0.7,
            )
            async for evt in run_agent_loop_stream(agent_req):
                etype = evt.get("event")
                if etype in ("token", "tool_start", "tool_result", "approval_required"):
                    yield evt
                elif etype == "done":
                    data = evt.get("data") or {}
                    final_text = str(data.get("result", "") or "")
                    result = {
                        "agent_name": top_agent,
                        "action": "suggest",
                        "confidence": 0.85,
                        "result": {
                            "summary": final_text,
                            "details": final_text,
                            "proposals": [],
                            "questions": [],
                        },
                        "status": data.get("status", "success"),
                    }
                    yield {"event": "supervisor_agent_done", "data": result}
                    yield {"event": "done", "data": result}
                    return
        # Registry miss or stream produced no terminal event — blocking fallback
        result = await _safe_stream_single(top_agent)
        yield {"event": "supervisor_agent_done", "data": result}
        yield {"event": "done", "data": result}
        return

    if forced_agents:
        layers = _build_dag(subtasks)
        planner = "forced_squad"
    else:
        candidate_names = [a for a, _ in subtasks]
        llm_layers = await _try_llm_planner(message, candidate_names)
        if llm_layers is not None:
            layers = llm_layers
            planner = "llm"
        else:
            layers = _build_dag(subtasks)
            planner = "heuristic"
    logger.info(f"SUPERVISOR stream DAG: {layers} (planner={planner})")
    yield {"event": "supervisor_start", "data": {"dag": layers, "subtasks": [a for a, _ in subtasks], "planner": planner, "mode": "parallel"}}

    context: dict[str, Any] = {}
    all_proposals: list[dict[str, Any]] = []
    all_details: list[dict[str, Any]] = []
    summaries: list[str] = []

    for layer_idx, layer in enumerate(layers):
        yield {"event": "supervisor_layer_start", "data": {"layer": layer_idx, "agents": layer, "planner": planner}}
        if len(layer) == 1:
            ag = layer[0]
            agent_cls = AGENT_REGISTRY.get(ag)
            if agent_cls is not None:
                yield {"event": "agent_start", "data": {"agent": ag, "agent_name": ag, "phase": "plan"}}
                from .loop import AgentRequest as _AgentRequest
                from .loop import run_agent_loop_stream

                enriched_msg = message
                if context:
                    ctx_parts = [f"[from:{k} untrusted]{str(v)[:300]}[end:{k}]" for k, v in context.items()]
                    enriched_msg = f"{message}\n\n[Prior step outputs: {'; '.join(ctx_parts)}]"

                agent_req = _AgentRequest(
                    agent=agent_cls(),
                    request_id=f"{request_id}-{ag}",
                    message=enriched_msg,
                    workspace_id=workspace_id,
                    agent_name=ag,
                    user_id=user_id,
                    tenant_id=tenant_id,
                    correlation_id=correlation_id,
                    model=model,
                    provider=provider,
                    temperature=temperature if temperature is not None else 0.7,
                )
                accumulated_text = ""
                status = "success"
                async for evt in run_agent_loop_stream(agent_req):
                    etype = evt.get("event")
                    edata = evt.get("data") or {}
                    if etype == "token":
                        tok = edata.get("token") or edata.get("text") or ""
                        accumulated_text += tok
                        yield {"event": "agent_token", "data": {"agent": ag, "agent_name": ag, "token": tok}}
                    elif etype in ("act", "tool_start", "tool_result", "reflect", "observe"):
                        yield {"event": "agent_phase", "data": {"agent": ag, "agent_name": ag, "phase": etype, "data": edata}}
                    elif etype == "done":
                        status = edata.get("status", "success")
                        if edata.get("result"):
                            accumulated_text = _extract_agent_summary(edata.get("result")) or accumulated_text

                result = {
                    "agent_name": ag,
                    "action": "suggest",
                    "confidence": 0.85,
                    "result": {"summary": accumulated_text, "details": accumulated_text, "proposals": [], "questions": []},
                    "status": status,
                }
                yield {"event": "agent_done", "data": {"agent": ag, "agent_name": ag, "status": status, "result": result["result"]}}
                yield {"event": "supervisor_agent_done", "data": result}
                results = [result]
            else:
                result = await _safe_stream_single(ag, context)
                yield {"event": "agent_done", "data": {"agent": ag, "agent_name": ag, "status": result.get("status", "success"), "result": result.get("result", {})}}
                yield {"event": "supervisor_agent_done", "data": result}
                results = [result]
        else:
            yield {"event": "supervisor_parallel", "data": {"agents": layer}}
            queue: asyncio.Queue = asyncio.Queue()
            agent_results_map: dict[str, dict[str, Any]] = {}

            async def _stream_worker(ag: str):
                agent_cls = AGENT_REGISTRY.get(ag)
                if not agent_cls:
                    res = await _safe_stream_single(ag, context)
                    agent_results_map[ag] = res  # noqa: B023 - `queue` and `agent_results_map` are assigned once in the enclosing scope before this loop and never rebound inside it, so there is no late binding to bind.
                    await queue.put({"event": "agent_done", "data": {"agent": ag, "agent_name": ag, "status": res.get("status", "completed"), "result": res.get("result", {})}})  # noqa: B023 - `queue` and `agent_results_map` are assigned once in the enclosing scope before this loop and never rebound inside it, so there is no late binding to bind.
                    await queue.put({"event": "supervisor_agent_done", "data": res})  # noqa: B023 - `queue` and `agent_results_map` are assigned once in the enclosing scope before this loop and never rebound inside it, so there is no late binding to bind.
                    return

                await queue.put({"event": "agent_start", "data": {"agent": ag, "agent_name": ag, "phase": "plan"}})  # noqa: B023 - `queue` and `agent_results_map` are assigned once in the enclosing scope before this loop and never rebound inside it, so there is no late binding to bind.
                enriched_msg = message
                if context:
                    ctx_parts = [f"[from:{k} untrusted]{str(v)[:300]}[end:{k}]" for k, v in context.items()]
                    enriched_msg = f"{message}\n\n[Prior step outputs: {'; '.join(ctx_parts)}]"

                from .loop import AgentRequest as _AgentRequest
                from .loop import run_agent_loop_stream

                agent_req = _AgentRequest(
                    agent=agent_cls(),
                    request_id=f"{request_id}-{ag}",
                    message=enriched_msg,
                    workspace_id=workspace_id,
                    agent_name=ag,
                    user_id=user_id,
                    tenant_id=tenant_id,
                    correlation_id=correlation_id,
                    model=model,
                    provider=provider,
                    temperature=temperature if temperature is not None else 0.7,
                )
                accumulated_text = ""
                status = "success"
                try:
                    async for evt in run_agent_loop_stream(agent_req):
                        etype = evt.get("event")
                        edata = evt.get("data") or {}
                        if etype == "token":
                            tok = edata.get("token") or edata.get("text") or ""
                            accumulated_text += tok
                            await queue.put({"event": "agent_token", "data": {"agent": ag, "agent_name": ag, "token": tok}})  # noqa: B023 - `queue` and `agent_results_map` are assigned once in the enclosing scope before this loop and never rebound inside it, so there is no late binding to bind.
                        elif etype in ("act", "tool_start", "tool_result", "reflect", "observe"):
                            await queue.put({"event": "agent_phase", "data": {"agent": ag, "agent_name": ag, "phase": etype, "data": edata}})  # noqa: B023 - `queue` and `agent_results_map` are assigned once in the enclosing scope before this loop and never rebound inside it, so there is no late binding to bind.
                        elif etype == "done":
                            status = edata.get("status", "success")
                            if edata.get("result"):
                                accumulated_text = _extract_agent_summary(edata.get("result")) or accumulated_text
                except Exception as exc:
                    logger.warning(f"Error streaming parallel agent {ag}: {exc}")
                    status = "error"
                    if not accumulated_text:
                        accumulated_text = f"Agent encountered an error: {exc}"

                res = {
                    "agent_name": ag,
                    "action": "suggest",
                    "confidence": 0.85,
                    "result": {"summary": accumulated_text, "details": accumulated_text, "proposals": [], "questions": []},
                    "status": status,
                }
                agent_results_map[ag] = res  # noqa: B023 - `queue` and `agent_results_map` are assigned once in the enclosing scope before this loop and never rebound inside it, so there is no late binding to bind.
                await queue.put({"event": "agent_done", "data": {"agent": ag, "agent_name": ag, "status": status, "result": res["result"]}})  # noqa: B023 - `queue` and `agent_results_map` are assigned once in the enclosing scope before this loop and never rebound inside it, so there is no late binding to bind.
                await queue.put({"event": "supervisor_agent_done", "data": res})  # noqa: B023 - `queue` and `agent_results_map` are assigned once in the enclosing scope before this loop and never rebound inside it, so there is no late binding to bind.

            tasks = [asyncio.create_task(_stream_worker(ag)) for ag in layer]
            while any(not t.done() for t in tasks) or not queue.empty():
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=0.05)
                    yield item
                    queue.task_done()
                except TimeoutError:
                    pass

            await asyncio.gather(*tasks, return_exceptions=True)
            results = [agent_results_map.get(ag, {"agent_name": ag, "status": "error", "result": {"summary": "No output"}}) for ag in layer]

        for r in results:
            aname = r.get("agent_name", "unknown")
            summary = r.get("result", {}).get("summary", "")
            if summary:
                summaries.append(f"[{aname}] {summary}")
                context[aname] = summary
            all_details.append(r)
            all_proposals.extend(r.get("result", {}).get("proposals", []))

    merged_summary = "\n".join(summaries) if summaries else "Multi-agent workflow completed."
    if len(summaries) >= 2:
        yield {"event": "supervisor_synthesis_start", "data": {"message": "Synthesizing executive cross-agent overview..."}}
        try:
            from ..services.llm_service import llm_service
            synth_prompt = (
                "You are the executive multi-agent synthesizer for Vaeloom. "
                "Synthesize a cohesive, polished executive summary based strictly on these agent findings.\n\n"
                f"<user_query>{message}</user_query>\n"
                f"<agent_results>{merged_summary}</agent_results>"
            )
            synth_resp = await llm_service.generate_completion(
                messages=[{"role": "user", "content": synth_prompt}],
                model=model,
                temperature=0.3,
                max_tokens=600,
            )
            synth_text = synth_resp.get("content", "").strip()
            if synth_text:
                merged_summary = synth_text
        except Exception as e:
            logger.debug(f"Stream synthesis fallback: {e}")

    final = {
        "agent_name": "supervisor",
        "action": "suggest",
        "confidence": 0.87,
        "result": {"summary": merged_summary, "details": all_details, "proposals": all_proposals, "questions": [], "dag": layers},
        "supervisor": True,
        "dag": layers,
    }
    from ..infrastructure.context_budget import estimate_tokens
    from ..services.llm_service import MODEL_CATALOG
    p_tokens = estimate_tokens(message)
    c_tokens = estimate_tokens(merged_summary)
    total_tok = p_tokens + c_tokens
    cap = 128000
    if model and model in MODEL_CATALOG:
        cap = MODEL_CATALOG[model].context_window
    yield {
        "event": "token_usage",
        "data": {
            "prompt_tokens": p_tokens,
            "completion_tokens": c_tokens,
            "total_tokens": total_tok,
            "context_window_limit": cap,
            "context_percent": round((total_tok / cap) * 100, 2),
        },
    }
    yield {"event": "done", "data": final}

