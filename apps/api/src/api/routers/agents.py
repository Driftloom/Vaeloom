import json
import logging
import uuid
from typing import Any

logger = logging.getLogger(__name__)

import contextlib

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..dependencies import get_current_user, get_tenant_id
from ..orchestrator.router import UserRequest, handle
from ..schemas.agent import (
    AgentCreate,
    AgentExecute,
    AgentResponse,
    AgentUpdate,
    ExecutionResponse,
    ScheduleRequest,
    ScheduleResponse,
)
from ..services.agent_service import agent_service
from ..services.memory_service import retrieve_grounding_dossier, retrieve_memory_and_vault_context
from ..services.skill_injection import parse_skill_pin

router = APIRouter()


# ── Canonical catalog + skills/tools mapping ───────────────────────
@router.get("/catalog", response_model=dict)
async def get_agent_catalog(
    current_user: dict = Depends(get_current_user),
):
    """Return enriched canonical agent catalog: agents + skills + tools used.

    Data is derived from orchestrator registry and tool definitions - not just DB rows.
    Works even when no agents have been persisted yet.
    """
    from ..orchestrator.router import AGENT_REGISTRY, MVP_CANONICAL_AGENTS
    from ..tools.definitions import ALL_TOOLS

    catalog = []
    for name, cls in AGENT_REGISTRY.items():
        inst = None
        try:
            inst = cls()
        except Exception:
            inst = None

        # Extract mission, tools, memory scopes, autonomy
        mission = getattr(inst or cls, "mission", "") or getattr(cls, "__doc__", "") or ""
        tools_declared = getattr(inst or cls, "tools", []) or []
        # tools may be Tool pydantic or plain; normalize to names
        tool_names: list[str] = []
        for t in tools_declared:
            if isinstance(t, dict):
                tool_names.append(t.get("name", str(t)))
            elif hasattr(t, "name"):
                tool_names.append(t.name)
            else:
                tool_names.append(str(t))

        # Resolve full tool definitions
        tool_defs = []
        for tn in tool_names:
            td = ALL_TOOLS.get(tn)
            if td:
                tool_defs.append({
                    "name": td.name,
                    "description": td.description,
                    "required_scope": td.required_scope,
                    "category": td.category,
                    "input_schema": td.input_schema,
                })
            else:
                tool_defs.append({"name": tn, "description": "", "required_scope": "unknown", "category": "unknown"})

        memory_scopes = getattr(inst or cls, "memory_scopes", None)
        if memory_scopes is not None and hasattr(memory_scopes, "model_dump"):
            memory_scopes_dict = memory_scopes.model_dump()
        elif memory_scopes is not None:
            memory_scopes_dict = {"read_types": getattr(memory_scopes, "read_types", []), "write_types": getattr(memory_scopes, "write_types", [])}
        else:
            memory_scopes_dict = {"read_types": [], "write_types": []}

        default_autonomy = getattr(inst or cls, "default_autonomy", "suggest")
        is_canonical = name in MVP_CANONICAL_AGENTS

        # Derive skills from category + tools (human readable)
        # Skills are capability labels shown in UI
        skills = []
        # Core skill from mission / name
        if name == "organization":
            skills = ["Document Organization", "Deduplication", "Folder Routing"]
        elif name == "memory":
            skills = ["Entity Extraction", "Knowledge Graph", "Memory Consolidation"]
        elif name == "resume":
            skills = ["Resume Generation", "Template Filling", "Variant Tailoring"]
        elif name == "ats":
            skills = ["ATS Scoring", "Keyword Gap", "Resume Audit"]
        elif name == "job_search":
            skills = ["Job Discovery", "Ranking", "Opportunity Match"]
        elif name == "application":
            skills = ["Application Draft", "Cover Letter", "Submission (Approval-Gated)"]
        elif name == "gmail":
            skills = ["Inbox Watch", "Deadline Extraction", "Draft-Only Email"]
        elif name == "scheduler":
            skills = ["Calendar Merge", "Conflict Check", "Reminder Dispatch"]
        elif name == "workspace":
            skills = ["Workspace Hierarchy", "Sprawl Detection", "Folder Cleanup"]
        elif name == "calendar":
            skills = ["Meeting Scheduling", "Conflict Detection", "Slot Optimization"]
        elif name == "internship":
            skills = ["Internship Discovery", "Requirement Matching", "Cycle Tracking"]
        elif name == "document":
            skills = ["Multi-Document Q&A", "Cross-Doc Synthesis", "Citation Tracing"]
        elif name == "pdf":
            skills = ["PDF Form Filling", "Field Detection", "Layout Compilation"]
        elif name == "self_improvement":
            skills = ["Accuracy Auditing", "Trajectory Critique", "Prompt Refinement"]
        else:
            # Enterprise extras: derive from tools
            skills = [td["name"].replace("_", " ").title() for td in tool_defs[:3]] or [name.title()]

        catalog.append({
            "name": name,
            "mission": mission.strip() if isinstance(mission, str) else str(mission),
            "tools": tool_defs,
            "tool_names": tool_names,
            "memory_scopes": memory_scopes_dict,
            "default_autonomy": default_autonomy,
            "is_canonical": is_canonical,
            "skills": skills,
            "category": "canonical" if is_canonical else "enterprise",
        })

    # Sort canonical first
    catalog.sort(key=lambda x: (0 if x["is_canonical"] else 1, x["name"]))

    return {
        "agents": catalog,
        "total": len(catalog),
        "canonical_count": sum(1 for c in catalog if c["is_canonical"]),
        "tool_definitions": {k: {"description": v.description, "category": v.category, "required_scope": v.required_scope} for k, v in ALL_TOOLS.items()},
    }


@router.post("", response_model=AgentResponse, status_code=201)
async def create_agent(
    dto: AgentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    user_id = current_user.get("sub") or current_user.get("user_id") if current_user else None
    agent = await agent_service.register_agent(dto=dto, tenant_id=tenant_id, user_id=user_id, db=db)
    return AgentResponse.model_validate(agent)


class ChatMessage(BaseModel):
    workspaceId: str
    message: str
    agentName: str | None = None
    agentNames: list[str] | None = None
    model: str | None = None
    temperature: float | None = 0.7
    maxTokens: int | None = 4096


async def _verify_workspace_access(workspace_id: str, current_user: dict, db: AsyncSession) -> None:
    """Verify caller owns or is member of workspace — fail-closed (IDOR guard).

    Returns 404 (not 403) to avoid workspace existence enumeration.
    Matches temporal.py _verify_workflow_workspace_access pattern.
    """
    from sqlalchemy import select as _sel

    from ..models.schema import Workspace, WorkspaceUser

    try:
        from uuid import UUID as _UUID

        ws_uuid = _UUID(str(workspace_id))
        uid = _UUID(str(current_user.get("sub") or current_user.get("user_id")))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid ID format")
    try:
        r1 = await db.execute(_sel(Workspace).where(Workspace.id == ws_uuid, Workspace.user_id == uid))
        if r1.scalar_one_or_none():
            return
        r2 = await db.execute(_sel(WorkspaceUser).where(WorkspaceUser.workspace_id == ws_uuid, WorkspaceUser.user_id == uid))
        if r2.scalar_one_or_none():
            return
        raise HTTPException(status_code=404, detail="Workspace not found")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="Authorization check failed")


@router.get("/commands", response_model=dict[str, Any])
async def get_agent_commands(
    workspace_id: str | None = Query(None, description="Optional workspace ID"),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Return dynamically discovered slash commands and UI metadata for all active agents."""
    from .agent_commands import get_agent_commands as _get_agent_commands
    return await _get_agent_commands(workspace_id=workspace_id, current_user=current_user)


class CapabilityTestRequest(BaseModel):
    workspace_id: str
    capability_name: str
    category: str
    input_payload: dict[str, Any] = {}


# The playground sends plural category labels ("tools", "agents"); the capability
# rows use singular ones. Both resolve to the same branch.
_CATEGORY_ALIASES: dict[str, str] = {
    "skill": "skill",
    "skills": "skill",
    "plugin": "plugin",
    "plugins": "plugin",
    "tool": "tool",
    "tools": "tool",
    "mcp": "mcp",
    "agent": "agent",
    "agents": "agent",
    "connector": "connector",
    "connectors": "connector",
}

NO_EXECUTABLE_RUNTIME = (
    "This category has no executable runtime; only its configuration was validated."
)

TOOL_VALIDATION_ONLY = (
    "The tool was NOT executed. This endpoint validates parameters against the "
    "tool's declared input schema only. For real execution call "
    "POST /api/v1/capabilities/{id}/test on the workspace capability row."
)

AGENT_NOT_RUN = (
    "No planning or execution run occurred. This endpoint read the agent's "
    "declared contract from the live registry and performed no LLM call."
)

_PLUGIN_REQUIRED_FIELDS: tuple[tuple[str, str], ...] = (
    ("name", "non-empty string"),
    ("version", "non-empty string"),
    ("author", "non-empty string"),
    ("description", "string"),
    ("license", "string"),
    ("min_app_version", "string"),
    ("entry_point", "non-empty string"),
)


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return []


def _validate_plugin_config(config: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    """Manifest validation for a plugin capability, mirroring RegisterPluginRequest."""
    errors: list[str] = []
    for field_name, expectation in _PLUGIN_REQUIRED_FIELDS:
        value = config.get(field_name)
        if expectation.startswith("non-empty"):
            if not isinstance(value, str) or not value.strip():
                errors.append(f"Plugin config field '{field_name}' is required and must be a {expectation}")
        elif value is None or not isinstance(value, str):
            errors.append(f"Plugin config field '{field_name}' is required and must be a {expectation}")

    tags = _as_list(config.get("tags"))
    if not tags:
        errors.append("Plugin config field 'tags' is required and must contain at least one tag")

    if not isinstance(config.get("permissions"), dict):
        errors.append("Plugin config field 'permissions' is required and must be an object")

    config_schema = config.get("config_schema")
    parsed_schema: dict[str, Any] | None = None
    if isinstance(config_schema, str):
        try:
            parsed_schema = json.loads(config_schema)
        except json.JSONDecodeError as exc:
            errors.append(f"Plugin config_schema is not valid JSON: {exc}")
            parsed_schema = None
    elif config_schema is not None:
        if not isinstance(config_schema, dict):
            errors.append("Plugin config_schema must be an object or a JSON object string")
        else:
            parsed_schema = config_schema

    return errors, {"config_schema": parsed_schema, "tags": tags}


async def _find_capability_row(db: AsyncSession, workspace_id: str, name: str, category: str):
    from ..services.capability_usage_service import find_capability

    return await find_capability(db, workspace_id=workspace_id, name=name, category=category)


@router.post("/capabilities/test")
async def test_capability(
    dto: CapabilityTestRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Validate a capability's real configuration. Executes nothing by default.

    Every response carries ``executed``. Nothing on this endpoint invents a
    result: a tool is schema-checked but not run, an agent's contract is read
    from the registry but no plan is produced, and an MCP capability reports a
    real discovery round trip or says that nothing was contacted.
    """
    import time

    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await _verify_workspace_access(dto.workspace_id, current_user, db)

    start_time = time.perf_counter()
    raw_category = dto.category.lower().strip()
    category = _CATEGORY_ALIASES.get(raw_category)
    if category is None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported category '{dto.category}'. "
                f"Expected one of: {sorted(set(_CATEGORY_ALIASES))}"
            ),
        )

    cap_name = dto.capability_name.strip()
    validation_errors: list[str] = []
    result_data: Any = None
    status = "success"
    executed = False

    if category == "skill":
        from ..services.capability_usage_service import record_usage_by_name
        from ..services.skill_catalog_service import (
            get_catalog_entry,
            resolve_skill_markdown,
            validate_skill_document,
        )

        row = await record_usage_by_name(
            db,
            workspace_id=dto.workspace_id,
            name=cap_name,
            category="skill",
        )
        catalog = get_catalog_entry(cap_name)
        config = dict(row.config or {}) if row is not None else {}
        markdown_doc, is_workspace_authored = resolve_skill_markdown(cap_name, config)
        required_scope = config.get("required_scope") or (catalog.required_scope if catalog else "")
        tags = _as_list(config.get("tags")) or (list(catalog.tags) if catalog else [])
        triggers = _as_list(config.get("triggers")) or (list(catalog.triggers) if catalog else [])

        result = validate_skill_document(
            markdown_doc=markdown_doc,
            required_scope=str(required_scope or ""),
            tags=tags,
            entry=catalog,
            triggers=triggers,
        )
        if row is not None:
            await db.commit()
        validation_errors = [v.message for v in result.violations]
        status = result.status
        result_data = {
            "skill": cap_name,
            "source": (
                "workspace"
                if is_workspace_authored
                else ("catalog" if catalog else ("workspace" if row is not None else "none"))
            ),
            "installed": row is not None,
            "rules_checked": result.rules_checked,
            "violations": [v.model_dump() for v in result.violations],
            "required_scope": required_scope or None,
            "tags": tags,
            "from_catalog": result.from_catalog,
            "usage_recorded": row is not None,
            "detail": result.detail,
        }

    elif category == "plugin":
        row = await _find_capability_row(db, dto.workspace_id, cap_name, "plugin")
        config = dict(row.config or {}) if row is not None else dict(dto.input_payload)
        errors, extra = _validate_plugin_config(config)
        validation_errors = errors
        status = "warning" if errors else "success"
        result_data = {
            "plugin": cap_name,
            "installed": row is not None,
            "validated_fields": [name for name, _ in _PLUGIN_REQUIRED_FIELDS] + ["tags", "permissions", "config_schema"],
            "config_schema": extra["config_schema"],
            "tags": extra["tags"],
            "detail": NO_EXECUTABLE_RUNTIME,
        }

    elif category == "tool":
        from ..tools.definitions import ALL_TOOLS

        tool_def = ALL_TOOLS.get(cap_name) or ALL_TOOLS.get(cap_name.lower().replace("-", "_"))
        if tool_def is None:
            validation_errors = [f"No built-in tool named '{cap_name}' is registered"]
            status = "warning"
            result_data = {
                "capability": cap_name,
                "note": "Not a built-in tool; workspace tools are validated via POST /api/v1/capabilities/{id}/test",
                "detail": TOOL_VALIDATION_ONLY,
            }
        else:
            schema = tool_def.input_schema or {}
            required_props = schema.get("required", []) or []
            for req_field in required_props:
                if req_field not in dto.input_payload or dto.input_payload[req_field] is None:
                    validation_errors.append(f"Missing required parameter '{req_field}' in input payload")
            status = "warning" if validation_errors else "success"
            result_data = {
                "tool": tool_def.name,
                "validation": "failed" if validation_errors else "passed",
                "missing": validation_errors,
                "expected_schema": schema,
                "category": tool_def.category,
                "required_scope": tool_def.required_scope,
                "validated_params": dict(dto.input_payload),
                "executed": False,
                "detail": TOOL_VALIDATION_ONLY,
            }

    elif category == "mcp":
        from ..routers.capabilities import probe_mcp_endpoint

        row = await _find_capability_row(db, dto.workspace_id, cap_name, "mcp")
        config = dict(row.config or {}) if row is not None else {}
        probe = await probe_mcp_endpoint(config)
        if probe["status"] == "connected":
            executed = True
            status = "success"
        elif probe["status"] == "skipped":
            status = "skipped"
        else:
            status = probe["status"]
            validation_errors = [probe["detail"]]
        result_data = {"mcp_server": cap_name, "installed": row is not None, **probe}

    elif category == "agent":
        from ..orchestrator.router import AGENT_REGISTRY
        from ..tools.definitions import ALL_TOOLS

        agent_cls = AGENT_REGISTRY.get(cap_name) or AGENT_REGISTRY.get(cap_name.lower().replace("-", "_"))
        if agent_cls is None:
            validation_errors = [f"No agent named '{cap_name}' is registered"]
            status = "warning"
            result_data = {
                "agent": cap_name,
                "registered": False,
                "detail": AGENT_NOT_RUN,
            }
        else:
            mission = getattr(agent_cls, "mission", "") or getattr(agent_cls, "__doc__", "") or ""
            default_autonomy = getattr(agent_cls, "default_autonomy", None)
            declared_tools = [t.name for t in (getattr(agent_cls, "tools", None) or [])]
            required_scopes = sorted(
                {
                    ALL_TOOLS[t].required_scope
                    for t in declared_tools
                    if t in ALL_TOOLS
                }
            )
            unresolved_tools = [t for t in declared_tools if t not in ALL_TOOLS]
            result_data = {
                "agent": cap_name,
                "registered": True,
                "class_name": getattr(agent_cls, "__name__", None),
                "mission": mission.strip() if isinstance(mission, str) else str(mission),
                "default_autonomy": default_autonomy,
                "declared_tools": declared_tools,
                "required_scopes": required_scopes,
                "unresolved_tools": unresolved_tools,
                "plan_proposal": None,
                "detail": AGENT_NOT_RUN,
            }

    else:  # connector
        from ..services.mcp_client_service import McpConfigError, validate_mcp_config

        row = await _find_capability_row(db, dto.workspace_id, cap_name, "connector")
        config = dict(row.config or {}) if row is not None else {}
        connector_type = str(config.get("type") or "")
        if not connector_type:
            validation_errors = ["Connector config has no 'type' field"]
        elif connector_type == "mcp":
            try:
                validate_mcp_config(config)
            except McpConfigError as exc:
                validation_errors = [f"Invalid MCP connector config: {exc}"]
        elif not str(config.get("api_key") or config.get("credentials") or "").strip() and not config.get("auth_type"):
            validation_errors = [
                "Connector config declares neither credentials nor an auth_type; nothing was contacted."
            ]
        status = "warning" if validation_errors else "success"
        result_data = {
            "connector": cap_name,
            "installed": row is not None,
            "connector_type": connector_type or None,
            "detail": NO_EXECUTABLE_RUNTIME,
        }

    duration_ms = max(1, int((time.perf_counter() - start_time) * 1000))

    return {
        "status": status,
        "capability": cap_name,
        "category": category,
        "executed": executed,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "execution_duration_ms": duration_ms,
        "validation_errors": validation_errors,
        "result": result_data,
    }


class CancelRun(BaseModel):
    workspaceId: str


@router.post("/runs/{request_id}/cancel", status_code=200)
async def cancel_run(
    request_id: str,
    dto: CancelRun,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cooperative cancellation of an active agent run (§31).

    Sets the durable cancel flag; the orchestrator loop (and any worker
    driving it) observes the flag before its next consequential step and
    terminates as cancelled/user_cancel without further side effects.
    Workspace binding is verified twice (caller membership + checkpoint
    ownership); unknown runs return 404 to avoid enumeration.
    """
    from ..orchestrator.state import load_or_create_state, request_cancel

    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    await _verify_workspace_access(dto.workspaceId, current_user, db)
    try:
        state = await load_or_create_state(request_id)
    except Exception:
        raise HTTPException(status_code=503, detail="Run lookup failed")
    if not state.phases or (state.workspace_id and str(state.workspace_id) != str(dto.workspaceId)):
        raise HTTPException(status_code=404, detail="Run not found")
    ok = await request_cancel(request_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Run not found")
    return {"request_id": request_id, "status": state.status if state.is_terminal else "cancel_requested",
            "failure_code": "CANCELLATION" if not state.is_terminal else None}


SLASH_COMMAND_AGENT_MAP: dict[str, str] = {
    "/ats-audit": "resume",
    "/ats": "ats",
    "/ats-resume-builder": "resume",
    "/tailor-resume": "resume",
    "/resume": "resume",
    "/resume-optimization": "resume",
    "/career-coaching": "career",
    "/career": "career",
    "/job-radar": "job_search",
    "/job-search": "job_search",
    "/job-discovery-radar": "job_search",
    "/jobs": "job_search",
    "/cover-letter": "resume",
    "/cover-letter-architect": "resume",
    "/interview-prep": "career",
    "/star-prep": "career",
    "/star-interview-prep": "career",
    "/salary-negotiation": "career",
    "/salary-negotiation-playbook": "career",
    "/organize": "organization",
    "/document": "document",
    # Dynamic expansion for full enterprise roster & auxiliary agents
    "/autoplan": "planning",
    "/plan": "planning",
    "/planning": "planning",
    "/slack": "slack",
    "/gmail": "gmail",
    "/email": "gmail",
    "/calendar": "calendar",
    "/schedule": "scheduler",
    "/scheduler": "scheduler",
    "/memory": "memory",
    "/remember": "memory",
    "/github": "github",
    "/code": "coding",
    "/coding": "coding",
    "/internship": "internship",
    "/pdf": "pdf",
    "/workspace": "workspace",
    "/analytics": "analytics",
    "/security": "security",
    "/recommend": "recommendation",
    "/learning": "learning",
    "/reflection": "reflection",
    "/self-improvement": "self_improvement",
    "/conversation": "conversation",
    "/qa": "qa",
}


@router.post("/chat", status_code=200)
async def chat(
    dto: ChatMessage,
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    High-level chat endpoint: auto-classifies intent, routes to the right agent,
    runs the agentic loop, and returns the result. If dto.agentName is provided
    (enterprise explicit routing), honors it with high confidence.
    """
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    # C2: strip an explicit `/skill:<slug>` pin before ANY consumer — retrieval
    # included — sees the message; only the residual is user text. A malformed
    # pin is treated as plain text (never silently rewritten), logged once
    # without echoing the message (it may contain PII).
    residual, pinned_skill, pin_malformed = parse_skill_pin(dto.message)
    if pin_malformed:
        logger.warning("SKILL_PIN malformed pin ignored; message treated as plain text")
    try:
        await _verify_workspace_access(dto.workspaceId, current_user, db)
        bg_context = await retrieve_memory_and_vault_context(dto.workspaceId, residual, db)
    finally:
        # Crucial P0 Fix: Release DB connection immediately before awaiting long-running orchestrator loop
        with contextlib.suppress(Exception):
            await db.commit()
        with contextlib.suppress(Exception):
            await db.close()
    # Trusted caller identity for downstream orchestration (graph branch).
    # Tenant prefers middleware request-state, falls back to JWT claims.
    _uid = current_user.get("sub") or current_user.get("user_id") if current_user else None
    _tenant = getattr(request.state, "tenant_id", None)
    if not _tenant and isinstance(current_user, dict):
        _tenant = current_user.get("tenant_id") or (current_user.get("tenant") if isinstance(current_user.get("tenant"), str) else None)
    full_message = f"{residual}\n\n{bg_context}" if bg_context else residual

    pref_agent = dto.agentName.strip().lower() if dto.agentName else None
    if not pref_agent and residual.strip().startswith("/"):
        first_token = residual.strip().split()[0].lower()
        pref_agent = SLASH_COMMAND_AGENT_MAP.get(first_token)

    req = UserRequest(
        request_id=str(uuid.uuid4()),
        message=full_message,
        workspace_id=dto.workspaceId,
        preferred_agent=pref_agent,
        user_id=str(_uid) if _uid else None,
        tenant_id=str(_tenant) if _tenant else None,
        model=dto.model,
        temperature=dto.temperature,
        agent_names=dto.agentNames,
        pinned_skill=pinned_skill,
    )
    result = await handle(req)
    return result


@router.post("/chat/stream", status_code=200)
async def chat_stream(
    dto: ChatMessage,
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Streaming orchestrator chat — phase-by-phase SSE.

    Events:
      intent → plan → act → tool_start/tool_result → observe → reflect → token* → approval_required? → done
    Uses the full 5-phase loop (not the simple execute path) with QA gate.
    """
    from ..agents.qa_agent.handler import QAAgent
    from ..config import settings
    from ..infrastructure.agent_eval import detect_adversarial_prompt
    from ..infrastructure.agent_observability import kill_switch
    from ..orchestrator.loop import AgentRequest, run_agent_loop_stream
    from ..orchestrator.router import AGENT_REGISTRY

    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    # C2: strip the pin before retrieval / classification / the LLM — every
    # consumer below sees only the residual; the slug travels as `pinned_skill`.
    # Malformed pin → plain text, logged once, never echoed (may contain PII).
    residual, pinned_skill, pin_malformed = parse_skill_pin(dto.message)
    if pin_malformed:
        logger.warning("SKILL_PIN malformed pin ignored; message treated as plain text")
    try:
        await _verify_workspace_access(dto.workspaceId, current_user, db)
        bg_context, dossier_items = await retrieve_grounding_dossier(dto.workspaceId, residual, db)
    finally:
        # Crucial P0 Fix: Release DB connection immediately before starting SSE stream
        with contextlib.suppress(Exception):
            await db.commit()
        with contextlib.suppress(Exception):
            await db.close()

    _uid = current_user.get("sub") or current_user.get("user_id") if current_user else None
    _tenant = getattr(request.state, "tenant_id", None)
    if not _tenant and isinstance(current_user, dict):
        _tenant = current_user.get("tenant_id") or (current_user.get("tenant") if isinstance(current_user.get("tenant"), str) else None)

    req_id = str(uuid.uuid4())
    preferred = dto.agentName.strip().lower() if dto.agentName else None
    if not preferred and residual.strip().startswith("/"):
        first_token = residual.strip().split()[0].lower()
        preferred = SLASH_COMMAND_AGENT_MAP.get(first_token)
    full_message = f"{residual}\n\n{bg_context}" if bg_context else residual

    async def event_gen():
        try:
            if dossier_items:
                from ..infrastructure.context_budget import estimate_tokens
                est_ctx = estimate_tokens(bg_context)
                yield f"event: grounding_dossier\ndata: {json.dumps({'memories': dossier_items, 'context_token_estimate': est_ctx}, default=str)}\n\n"

            # ── Explicit parallel agent squad execution ───────────────
            # C2 note: a `/skill:` pin on a supervisor-routed message is not
            # propagated into run_supervisor_stream this pass — sub-agents see
            # the residual only. The decision is reversible; provenance
            # (applied=false, reason=supervisor_route) arrives with the
            # run-record wave.
            if dto.agentNames and len(dto.agentNames) > 1:
                try:
                    from ..orchestrator.supervisor import run_supervisor_stream
                    yield f"event: supervisor_start\ndata: {json.dumps({'message': 'Executing parallel agent squad', 'agents': dto.agentNames, 'mode': 'parallel'})}\n\n"
                    async for sup_evt in run_supervisor_stream(
                        full_message,
                        dto.workspaceId,
                        req_id,
                        user_id=str(_uid) if _uid else None,
                        tenant_id=str(_tenant) if _tenant else None,
                        forced_agents=dto.agentNames,
                        model=dto.model,
                        temperature=dto.temperature,
                    ):
                        yield f"event: {sup_evt.get('event','data')}\ndata: {json.dumps(sup_evt.get('data', {}))}\n\n"
                        if sup_evt.get("event") == "done":
                            return
                    return
                except Exception as e:
                    yield f"event: supervisor_error\ndata: {json.dumps({'message': str(e), 'fallback': 'single-agent'})}\n\n"

            # ── Supervisor multi-agent fast-path (before single-agent classification) ──
            # If message looks like a multi-intent complex goal and no explicit agent forced,
            # delegate to the supervisor streaming DAG instead of single-agent loop.
            if not preferred:
                try:
                    from ..orchestrator.supervisor import is_multi_agent_request as _is_multi
                    from ..orchestrator.supervisor import run_supervisor_stream
                    if _is_multi(full_message):
                        yield f"event: supervisor_start\ndata: {json.dumps({'message': 'Complex multi-step goal detected — delegating to specialist team'})}\n\n"
                        async for sup_evt in run_supervisor_stream(
                            full_message,
                            dto.workspaceId,
                            req_id,
                            user_id=str(_uid) if _uid else None,
                            tenant_id=str(_tenant) if _tenant else None,
                            model=dto.model,
                            temperature=dto.temperature,
                        ):
                            yield f"event: {sup_evt.get('event','data')}\ndata: {json.dumps(sup_evt.get('data', {}))}\n\n"
                            if sup_evt.get("event") == "done":
                                # QA gate for supervisor output
                                final = sup_evt.get("data", {})
                                summary = final.get("result", {}).get("summary", "") if isinstance(final.get("result"), dict) else str(final.get("result", ""))
                                qa = QAAgent()
                                agent_output = {"agent_name": "supervisor", "action": "suggest", "confidence": 0.87, "result": {"summary": summary, "details": None, "proposals": [], "questions": []}}
                                for attempt in range(3):
                                    qa_res = await qa.validate(agent_output)
                                    yield f"event: qa\ndata: {json.dumps({'attempt': attempt+1, 'decision': qa_res.decision, 'issues': qa_res.issues})}\n\n"
                                    if qa_res.decision == "approved":
                                        break
                                return
                        return
                except Exception as e:
                    # Fall through to single-agent on supervisor error
                    yield f"event: supervisor_error\ndata: {json.dumps({'message': str(e), 'fallback': 'single-agent'})}\n\n"

            # ── 1. Intent classification & execution planning ───────
            plan = None
            if preferred and preferred in AGENT_REGISTRY:
                agent_name, confidence = preferred, 0.98
            else:
                from api.orchestrator.router import route_intent_and_plan
                agent_name, confidence, plan = await route_intent_and_plan(
                    full_message,
                    workspace_id=str(dto.workspaceId) if dto.workspaceId else None,
                )
            yield f"event: intent\ndata: {json.dumps({'agent': agent_name, 'confidence': confidence, 'request_id': req_id})}\n\n"
            if plan:
                plan_data = plan.model_dump() if hasattr(plan, "model_dump") else (plan.dict() if hasattr(plan, "dict") else {"plan_id": getattr(plan, "plan_id", "plan_default")})
                yield f"event: plan\ndata: {json.dumps(plan_data, default=str)}\n\n"

            # ── MVP scope lock ──────────────────────────────────
            if settings.mvp_scope_enforced and not getattr(settings, "enterprise_routes_enabled", False) and agent_name not in __import__('api.orchestrator.router', fromlist=['MVP_CANONICAL_AGENTS']).MVP_CANONICAL_AGENTS:
                yield f"event: out_of_scope\ndata: {json.dumps({'agent': agent_name, 'message': f'{agent_name} is outside MVP scope'})}\n\n"
                yield f"event: done\ndata: {json.dumps({'status': 'out_of_scope'})}\n\n"
                return

            # ── 2. Low confidence / General conversation fallback ─
            if confidence < 0.7:
                try:
                    logger.info(f"Low confidence ({confidence:.2f}) for '{residual[:50]}' — invoking conversational LLM fallback")
                    from api.services.llm_service import llm_service
                    conv_system = (
                        "You are Vaeloom, an empathetic AI career companion and executive partner. "
                        "The user asked something that does not cleanly match a specialized tool. "
                        "Respond warmly, thoughtfully, and helpfully. "
                        "If appropriate, guide them toward what you can do (Resumes, Job Search, ATS Scoring, Career Strategy, Interview Prep, Scheduling). "
                        "Keep your response concise, psychologically grounding, and encouraging."
                    )
                    conv_resp = await llm_service.generate_completion(
                        messages=[
                            {"role": "system", "content": conv_system},
                            {"role": "user", "content": residual},
                        ],
                        temperature=0.7,
                        max_tokens=512,
                    )
                    conv_content = conv_resp.get("content", "").strip()
                    if conv_content:
                        from api.orchestrator.proposals_engine import action_proposal_engine
                        dyn_proposals = await action_proposal_engine.generate_proposals(
                            query=residual,
                            workspace_id=str(dto.workspaceId) if dto.workspaceId else "00000000-0000-0000-0000-000000000000",
                        )
                        chips = [p.title for p in dyn_proposals]
                        yield f"event: token\ndata: {json.dumps({'token': conv_content, 'text': conv_content}, default=str)}\n\n"
                        yield f"event: done\ndata: {json.dumps({'status': 'completed', 'result': {'summary': conv_content, 'action_chips': chips}}, default=str)}\n\n"
                        return
                except Exception as ce:
                    logger.warning(f"Conversational streaming fallback failed: {ce}")

                from api.orchestrator.proposals_engine import action_proposal_engine
                dyn_proposals = await action_proposal_engine.generate_proposals(
                    query=residual,
                    workspace_id=str(dto.workspaceId) if dto.workspaceId else "00000000-0000-0000-0000-000000000000",
                )
                chips = [p.title for p in dyn_proposals]
                consultative_msg = "I want to make sure I guide you to the highest leverage tool. What would you like to focus on?"
                yield f"event: ask_clarification\ndata: {json.dumps({'confidence': confidence, 'questions': [consultative_msg], 'action_chips': chips}, default=str)}\n\n"
                yield f"event: done\ndata: {json.dumps({'status': 'needs_clarification', 'result': {'summary': consultative_msg, 'action_chips': chips}}, default=str)}\n\n"
                return


            # ── 3. Guards ───────────────────────────────────────
            if not kill_switch.is_enabled(agent_name):
                _msg = f"Agent '{agent_name}' is disabled"
                yield f"event: error\ndata: {json.dumps({'message': _msg}, default=str)}\n\n"
                yield "event: done\ndata: {}\n\n"
                return
            adversarial = detect_adversarial_prompt(residual)
            if adversarial and any(d.get("severity") == "critical" for d in adversarial):
                yield f"event: error\ndata: {json.dumps({'message': 'Input flagged by security filter'}, default=str)}\n\n"
                yield "event: done\ndata: {}\n\n"
                return

            # ── 4. LangGraph state machine vs ReAct loop dispatch ──
            try:
                from ..graph.runner import run_graph_direct, should_use_graph
                if should_use_graph(req_id):
                    logger.info(f"Dispatching request {req_id} via LangGraph state machine")
                    graph_ctx = {
                        "workspace_id": str(dto.workspaceId),
                        "user_id": str((current_user.get("sub") or current_user.get("user_id")) if current_user else ""),
                        "agent_id": agent_name,
                        "request_id": req_id,
                        "correlation_id": req_id,
                        "tenant_id": str(current_user.get("tenant_id") or ""),
                        "task": residual,
                    }
                    graph_res = await run_graph_direct(graph_ctx)
                    summary = graph_res.get("summary") or str(graph_res.get("result", ""))
                    if not summary and "final_answer" in graph_res:
                        summary = str(graph_res["final_answer"])
                    yield f"event: token\ndata: {json.dumps({'token': summary}, default=str)}\n\n"
                    yield f"event: done\ndata: {json.dumps({'status': 'completed', 'result': summary}, default=str)}\n\n"
                    return
            except Exception as ge:
                logger.warning(f"LangGraph execution bypassed/failed, continuing via ReAct loop: {ge}")

            agent_cls = AGENT_REGISTRY.get(agent_name)
            if not agent_cls:
                yield f"event: error\ndata: {json.dumps({'message': f'No agent for {agent_name}'}, default=str)}\n\n"
                yield "event: done\ndata: {}\n\n"
                return
            agent = agent_cls()
            agent_req = AgentRequest(
                agent=agent,
                request_id=req_id,
                message=full_message,
                workspace_id=dto.workspaceId,
                agent_name=agent_name,
                db=db,
                user_id=(current_user.get("sub") or current_user.get("user_id")) if current_user else None,
                correlation_id=req_id,
                execution_plan=plan,
                model=dto.model,
                temperature=dto.temperature or 0.7,
                pinned_skill=pinned_skill,
            )

            final_summary = ""
            async for evt in run_agent_loop_stream(agent_req):
                ev_type = evt.get("event", "data")
                ev_data = evt.get("data", {})
                # Capture final summary for QA gate
                if ev_type == "done":
                    final_summary = ev_data.get("result", "") if isinstance(ev_data, dict) else str(ev_data)
                    # ── QA Gate (streamed) ──────────────────────
                    qa = QAAgent()
                    agent_output = {"agent_name": agent_name, "action": "suggest", "confidence": confidence, "result": {"summary": final_summary, "details": None, "proposals": [], "questions": []}}
                    for attempt in range(3):
                        qa_res = await qa.validate(agent_output)
                        yield f"event: qa\ndata: {json.dumps({'attempt': attempt+1, 'decision': qa_res.decision, 'issues': qa_res.issues}, default=str)}\n\n"
                        if qa_res.decision == "approved":
                            break
                    # Surface pending approvals
                    try:
                        from ..orchestrator.loop import fetch_pending_approvals
                        pending = await fetch_pending_approvals(dto.workspaceId)
                        for p in pending:
                            yield f"event: approval_required\ndata: {json.dumps(p, default=str)}\n\n"
                    except Exception:
                        pass
                    from ..infrastructure.context_budget import estimate_tokens
                    from ..services.llm_service import MODEL_CATALOG
                    p_tok = estimate_tokens(full_message)
                    c_tok = estimate_tokens(final_summary)
                    tot_tok = p_tok + c_tok
                    cap = 128000
                    if dto.model and dto.model in MODEL_CATALOG:
                        cap = MODEL_CATALOG[dto.model].context_window
                    yield f"event: token_usage\ndata: {json.dumps({'prompt_tokens': p_tok, 'completion_tokens': c_tok, 'total_tokens': tot_tok, 'context_window_limit': cap, 'context_percent': round((tot_tok / cap) * 100, 2)}, default=str)}\n\n"
                    yield f"event: {ev_type}\ndata: {json.dumps(ev_data, default=str)}\n\n"
                    return
                # Forward with SSE framing — split token events individually already handled in loop_stream
                yield f"event: {ev_type}\ndata: {json.dumps(ev_data, default=str)}\n\n"

            # Fallback done if loop didn't emit it
            from ..infrastructure.context_budget import estimate_tokens
            from ..services.llm_service import MODEL_CATALOG
            p_tok = estimate_tokens(full_message)
            c_tok = estimate_tokens(final_summary)
            tot_tok = p_tok + c_tok
            cap = 128000
            if dto.model and dto.model in MODEL_CATALOG:
                cap = MODEL_CATALOG[dto.model].context_window
            yield f"event: token_usage\ndata: {json.dumps({'prompt_tokens': p_tok, 'completion_tokens': c_tok, 'total_tokens': tot_tok, 'context_window_limit': cap, 'context_percent': round((tot_tok / cap) * 100, 2)}, default=str)}\n\n"
            yield f"event: done\ndata: {json.dumps({'status': 'completed', 'result': final_summary}, default=str)}\n\n"

        except Exception as e:
            yield f"event: error\ndata: {json.dumps({'message': str(e)}, default=str)}\n\n"
            yield "event: done\ndata: {}\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("", response_model=dict)
async def list_agents(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    limit: int | None = Query(default=None, ge=1, le=100, description="Standard pagination page size (wins over page/page_size)"),
    offset: int | None = Query(default=None, ge=0, description="Standard pagination rows to skip"),
    category: str | None = Query(None),
    search: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    from ..utils.pagination import resolve_page_params
    page, page_size = resolve_page_params(page, page_size, limit, offset)
    agents, total = await agent_service.list_agents(
        db=db, page=page, page_size=page_size, tenant_id=tenant_id,
        category=category, search=search,
    )
    return {
        "agents": [AgentResponse.model_validate(a) for a in agents],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/models", response_model=dict)
async def get_models(
    workspace_id: str | None = Query(default=None),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return authentic live foundation model matrix reporting platform-managed vs BYOK availability."""
    from ..config import settings
    user_id = current_user.get("sub") or current_user.get("user_id") if current_user else None

    if workspace_id:
        await _verify_workspace_access(workspace_id, current_user, db)

    has_user_openai = False
    has_user_anthropic = False
    if user_id:
        try:
            from ..services.provider_key_service import provider_key_service
            res_oa = await provider_key_service.resolve_effective(db, str(user_id), "openai", workspace_id=str(workspace_id) if workspace_id else None)
            if res_oa and res_oa.get("key"):
                has_user_openai = True
        except Exception:
            pass
        try:
            from ..services.provider_key_service import provider_key_service
            res_ant = await provider_key_service.resolve_effective(db, str(user_id), "anthropic", workspace_id=str(workspace_id) if workspace_id else None)
            if res_ant and res_ant.get("key"):
                has_user_anthropic = True
        except Exception:
            pass

    has_system_openai = bool(getattr(settings, "openai_api_key", None))
    has_system_anthropic = bool(getattr(settings, "anthropic_api_key", None))
    has_groq = bool(getattr(settings, "groq_api_key", None) or (getattr(settings, "llm_provider", None) == "groq" and getattr(settings, "llm_api_key", None)))
    has_gemini = bool(getattr(settings, "gemini_api_key", None))
    has_ollama = bool(getattr(settings, "ollama_api_key", None) or getattr(settings, "ollama_base_url", None))
    has_jev = bool(getattr(settings, "jev_api_key", None))

    models = [
        {
            "id": "gemma4:31b",
            "name": "Ollama Cloud Gemma 4 31B",
            "provider": "ollama",
            "tier": "balanced",
            "maxTokens": 32768,
            "costPer1kInput": 0.0,
            "costPer1kOutput": 0.0,
            "status": "ready" if has_ollama else "degraded",
            "systemRole": "system2",
            "isPlatformManaged": True,
            "isDefault": True,
            "badge": "🟢 Platform Active (System 2)",
            "description": "Enterprise generative synthesis with XML context fencing & citation grounding.",
        },
        {
            "id": "typesafe-ai/jev",
            "name": "TypeSafe AI Jev",
            "provider": "typesafe",
            "tier": "fast",
            "maxTokens": 8192,
            "costPer1kInput": 0.0,
            "costPer1kOutput": 0.0,
            "status": "ready" if has_jev else "degraded",
            "systemRole": "system1",
            "isPlatformManaged": True,
            "isDefault": False,
            "badge": "⚡ System 1 Highway (<50ms)",
            "description": "Sub-50ms deterministic action routing & semantic similarity scoring.",
        },
        {
            "id": "openai/gpt-oss-120b",
            "name": "Groq GPT-OSS 120B",
            "provider": "groq",
            "tier": "fast",
            "maxTokens": 131072,
            "costPer1kInput": 0.00015,
            "costPer1kOutput": 0.0006,
            "status": "ready" if has_groq else "degraded",
            "systemRole": "system2",
            "isPlatformManaged": True,
            "isDefault": False,
            "badge": "🟢 Platform Active",
            "description": "Ultra-low-latency LPU inference for high-speed agentic execution.",
        },
        {
            "id": "gemini-3.5-flash",
            "name": "Gemini 3.5 Flash",
            "provider": "google",
            "tier": "fast",
            "maxTokens": 1000000,
            "costPer1kInput": 0.000075,
            "costPer1kOutput": 0.0003,
            "status": "ready" if has_gemini else "degraded",
            "systemRole": "system2",
            "isPlatformManaged": True,
            "isDefault": False,
            "badge": "🟢 Platform Active",
            "description": "1M token long-context processing for large document corpora.",
        },
        {
            "id": "gpt-4o",
            "name": "OpenAI GPT-4o",
            "provider": "openai",
            "tier": "powerful",
            "maxTokens": 128000,
            "costPer1kInput": 0.0025,
            "costPer1kOutput": 0.01,
            "status": "ready" if (has_system_openai or has_user_openai) else "byok_required",
            "systemRole": "byok",
            "isPlatformManaged": has_system_openai,
            "isDefault": False,
            "badge": "🟢 Active (BYOK)" if has_user_openai else ("🟢 Platform Active" if has_system_openai else "🔑 BYOK Required"),
            "description": "Requires your OpenAI API Key. Configure in Workspace Settings > BYOK." if not (has_system_openai or has_user_openai) else "Advanced multi-modal reasoning and code generation.",
        },
        {
            "id": "claude-3-5-sonnet-20241022",
            "name": "Claude 3.5 Sonnet",
            "provider": "anthropic",
            "tier": "powerful",
            "maxTokens": 200000,
            "costPer1kInput": 0.003,
            "costPer1kOutput": 0.015,
            "status": "ready" if (has_system_anthropic or has_user_anthropic) else "byok_required",
            "systemRole": "byok",
            "isPlatformManaged": has_system_anthropic,
            "isDefault": False,
            "badge": "🟢 Active (BYOK)" if has_user_anthropic else ("🟢 Platform Active" if has_system_anthropic else "🔑 BYOK Required"),
            "description": "Requires your Anthropic API Key. Configure in Workspace Settings > BYOK." if not (has_system_anthropic or has_user_anthropic) else "High-fidelity strategic writing and complex reasoning.",
        },
    ]

    for m in models:
        m["healthStatus"] = m["status"]
        m["health_status"] = m["status"]
        m["isActive"] = m.get("isDefault", False)

    return {
        "active_default": "gemma4:31b",
        "default_model": "gpt-4o-mini",
        "defaultModel": "gpt-4o-mini",
        "models": models,
        "total": len(models),
        "platform_managed_count": sum(1 for m in models if m["isPlatformManaged"]),
        "byok_required_count": sum(1 for m in models if m["status"] == "byok_required"),
    }


@router.get("/{agent_id}", response_model=AgentResponse)
async def get_agent(
    agent_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    agent = await agent_service.get_agent(db, agent_id, tenant_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return AgentResponse.model_validate(agent)


@router.post("/{agent_id}/execute")
async def execute_agent(
    agent_id: uuid.UUID,
    dto: AgentExecute,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    user_id = current_user.get("sub") or current_user.get("user_id") if current_user else None

    if dto.stream:
        async def event_stream():
            try:
                yield "event: start\ndata: {}\n\n"
                async for chunk in agent_service.execute_agent_stream(db, agent_id, dto, tenant_id, user_id):
                    yield f"data: {json.dumps(chunk)}\n\n"
                yield "event: done\ndata: {}\n\n"
            except ValueError as e:
                yield f"event: error\ndata: {json.dumps({'message': str(e)})}\n\n"
            except Exception as e:
                yield f"event: error\ndata: {json.dumps({'message': str(e)})}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    try:
        execution = await agent_service.execute_agent(db, agent_id, dto, tenant_id, user_id)
        return ExecutionResponse.model_validate(execution)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/{agent_id}/executions", response_model=dict)
async def list_executions(
    agent_id: uuid.UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    limit: int | None = Query(default=None, ge=1, le=100, description="Standard pagination page size (wins over page/page_size)"),
    offset: int | None = Query(default=None, ge=0, description="Standard pagination rows to skip"),
    status: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    from ..utils.pagination import resolve_page_params
    page, page_size = resolve_page_params(page, page_size, limit, offset)
    executions, total = await agent_service.list_executions(
        db=db, agent_id=agent_id, page=page, page_size=page_size,
        tenant_id=tenant_id, status=status,
    )
    return {
        "executions": [ExecutionResponse.model_validate(e) for e in executions],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.put("/{agent_id}", response_model=AgentResponse)
async def update_agent(
    agent_id: uuid.UUID,
    dto: AgentUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    agent = await agent_service.update_agent(agent_id, dto, db, tenant_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return AgentResponse.model_validate(agent)


@router.delete("/{agent_id}", status_code=204)
async def deactivate_agent(
    agent_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    deleted = await agent_service.deactivate_agent(agent_id, db, tenant_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Agent not found")


@router.post("/{agent_id}/run", response_model=ExecutionResponse)
async def run_agent(
    agent_id: uuid.UUID,
    dto: AgentExecute,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    tenant_id: str | None = Depends(get_tenant_id),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = current_user.get("sub") or current_user.get("user_id") if current_user else None
    try:
        execution = await agent_service.execute_agent(db, agent_id, dto, tenant_id, user_id)
        return ExecutionResponse.model_validate(execution)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/{agent_id}/schedule", response_model=ScheduleResponse, status_code=201)
async def schedule_agent(
    agent_id: uuid.UUID,
    dto: ScheduleRequest,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    schedule = await agent_service.schedule_agent(
        agent_id=agent_id, cron=dto.cron, input=dto.input, enabled=dto.enabled, db=db,
    )
    await db.commit()
    # Shadow Temporal schedule (fail-open)
    try:
        import asyncio as _aio

        from ..temporal.schedules import create_or_update_schedule

        ws = None
        try:
            # Try to derive workspace from agent row
            from sqlalchemy import select as _sel

            from ..models.schema import Agent as _Agent

            r = await db.execute(_sel(_Agent.workspace_id).where(_Agent.id == agent_id))
            row = r.first()
            if row and row[0]:
                ws = str(row[0])
        except Exception:
            ws = None
        if not ws and isinstance(dto.input, dict):
            ws = dto.input.get("workspace_id") or dto.input.get("workspaceId")  # type: ignore[union-attr]
        _aio.create_task(create_or_update_schedule(str(schedule.id), dto.cron, ws, payload={"agent_id": str(agent_id), "input": dto.input or {}}))
    except Exception:
        pass
    return ScheduleResponse.model_validate(schedule)


