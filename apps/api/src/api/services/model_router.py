"""Enterprise Model Router, Circuit Breaker, and Cost Tracking.

Selects the appropriate LLM model dynamically based on task complexity, provider health,
circuit-breaker telemetry, and workspace/tenant policies.
Tracks per-agent token usage and cost with audit-grade precision.
"""

import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


@dataclass
class ModelConfig:
    name: str
    provider: str  # "openai", "anthropic", "groq", "google", "ollama", "typesafe", "openrouter", "mistral", "custom"
    max_tokens: int
    cost_per_1k_input: float  # USD per 1K input tokens
    cost_per_1k_output: float  # USD per 1K output tokens
    tier: str  # "fast", "balanced", "powerful"
    health_status: str = "healthy"  # "healthy", "degraded", "unhealthy"
    is_active: bool = True
    display_name: str = ""
    cognitive_role: str = "system2"  # "system1" | "system2" | "byok"
    supports_reasoning_effort: bool = False
    is_platform_managed: bool = False
    description: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


def infer_reasoning_effort_support(model_id: str) -> bool:
    """Return True only for model IDs known to accept reasoning/thinking effort controls."""
    m = (model_id or "").strip().lower()
    base = m.split("/", 1)[-1]
    if base.startswith(("o1", "o3", "o4-mini", "gpt-5")):
        return True
    if "claude-3-7" in base or "claude-sonnet-4" in base or "claude-opus-4" in base:
        return True
    if "gemini-2.5" in base or "deepseek-r1" in base or "qwq" in base:
        return True
    cfg = MODEL_CATALOG.get(model_id)
    return bool(cfg and cfg.supports_reasoning_effort)


def resolve_reasoning_effort(
    requested: str | None,
    task_type: str = "general",
    model_id: str | None = None,
) -> str | None:
    """Resolve an effective reasoning_effort string, returning None if unsupported.

    Never sends ``reasoning_effort`` to models that do not advertise support,
    preventing HTTP 400 errors and avoiding fake UI knobs.
    """
    if not requested or not model_id:
        return None
    req = requested.strip().lower()
    if req not in ("auto", "low", "medium", "high"):
        return None
    if not infer_reasoning_effort_support(model_id):
        return None
    if req != "auto":
        return req
    tier = TASK_MODEL_MAP.get(task_type, "balanced")
    if tier == "fast":
        return "low"
    if tier == "powerful":
        return "high"
    return "medium"


# Authoritative single-source-of-truth model catalog.
DEFAULT_MODEL_CATALOG: dict[str, ModelConfig] = {
    # Platform-managed defaults
    "gemma4:31b": ModelConfig(
        "gemma4:31b", "ollama", 32768, 0.0, 0.0, "balanced",
        display_name="Ollama Cloud Gemma 4 31B",
        cognitive_role="system2",
        is_platform_managed=True,
        description="Balanced general synthesis grounded in your workspace documents and notes.",
    ),
    "typesafe-ai/jev": ModelConfig(
        "typesafe-ai/jev", "typesafe", 8192, 0.0, 0.0, "fast",
        display_name="TypeSafe AI Jev",
        cognitive_role="system1",
        is_platform_managed=True,
        description="Low-latency routing and semantic matching.",
    ),
    # Groq Cloud
    "openai/gpt-oss-120b": ModelConfig(
        "openai/gpt-oss-120b", "groq", 131072, 0.00015, 0.0006, "fast",
        display_name="Groq GPT-OSS 120B",
        cognitive_role="system2",
        is_platform_managed=True,
        description="Fast inference for responsive agent runs.",
    ),
    "openai/gpt-oss-20b": ModelConfig(
        "openai/gpt-oss-20b", "groq", 131072, 0.00008, 0.0002, "fast",
        display_name="Groq GPT-OSS 20B",
        cognitive_role="system2",
        is_platform_managed=True,
        description="Compact fast model for lightweight tasks.",
    ),
    "qwen/qwen3.8-27b": ModelConfig(
        "qwen/qwen3.8-27b", "groq", 131072, 0.00010, 0.0003, "fast",
        display_name="Groq Qwen 3.8 27B",
        cognitive_role="system2",
        is_platform_managed=True,
        description="Fast multilingual model on Groq.",
    ),
    # Google Gemini
    "gemini-3.5-flash": ModelConfig(
        "gemini-3.5-flash", "google", 1000000, 0.000075, 0.0003, "fast",
        display_name="Gemini 3.5 Flash",
        cognitive_role="system2",
        is_platform_managed=True,
        description="Long-context processing for large document sets.",
    ),
    "gemini-2.5-pro": ModelConfig(
        "gemini-2.5-pro", "google", 1000000, 0.00125, 0.005, "powerful",
        display_name="Gemini 2.5 Pro",
        cognitive_role="byok",
        supports_reasoning_effort=True,
        description="Deep reasoning over long documents and complex workflows.",
    ),
    "gemini-3.6-flash": ModelConfig(
        "gemini-3.6-flash", "google", 1000000, 0.000075, 0.0003, "fast",
        display_name="Gemini 3.6 Flash",
        cognitive_role="system2",
        is_platform_managed=True,
        description="Fast long-context generation.",
    ),
    "gemini-embedding-2": ModelConfig(
        "gemini-embedding-2", "google", 8192, 0.0, 0.0, "fast",
        display_name="Gemini Embedding 2",
        cognitive_role="system1",
    ),
    # OpenAI
    "gpt-4o-mini": ModelConfig(
        "gpt-4o-mini", "openai", 128000, 0.00015, 0.0006, "fast",
        display_name="OpenAI GPT-4o mini",
        cognitive_role="byok",
        description="Low-cost general assistant model.",
    ),
    "gpt-4o": ModelConfig(
        "gpt-4o", "openai", 128000, 0.0025, 0.01, "powerful",
        display_name="OpenAI GPT-4o",
        cognitive_role="byok",
        description="Advanced reasoning and multimodal synthesis.",
    ),
    "o3-mini": ModelConfig(
        "o3-mini", "openai", 200000, 0.0011, 0.0044, "powerful",
        display_name="OpenAI o3-mini",
        cognitive_role="byok",
        supports_reasoning_effort=True,
        description="Tunable reasoning effort for structured analysis and code.",
    ),
    "gpt-4-turbo": ModelConfig(
        "gpt-4-turbo", "openai", 128000, 0.01, 0.03, "powerful",
        display_name="OpenAI GPT-4 Turbo",
        cognitive_role="byok",
    ),
    "text-embedding-3-small": ModelConfig(
        "text-embedding-3-small", "openai", 8191, 0.00002, 0.0, "fast",
        display_name="OpenAI Embedding Small",
        cognitive_role="system1",
    ),
    "text-embedding-3-large": ModelConfig(
        "text-embedding-3-large", "openai", 8191, 0.00013, 0.0, "balanced",
        display_name="OpenAI Embedding Large",
        cognitive_role="system1",
    ),
    # Anthropic
    "claude-3-haiku-20240307": ModelConfig(
        "claude-3-haiku-20240307", "anthropic", 200000, 0.00025, 0.00125, "fast",
        display_name="Claude 3 Haiku",
        cognitive_role="byok",
    ),
    "claude-3-5-sonnet-20241022": ModelConfig(
        "claude-3-5-sonnet-20241022", "anthropic", 200000, 0.003, 0.015, "balanced",
        display_name="Claude 3.5 Sonnet",
        cognitive_role="byok",
        description="Strong writing and multi-step reasoning.",
    ),
    "claude-3-7-sonnet-20250219": ModelConfig(
        "claude-3-7-sonnet-20250219", "anthropic", 200000, 0.003, 0.015, "powerful",
        display_name="Claude 3.7 Sonnet",
        cognitive_role="byok",
        supports_reasoning_effort=True,
        description="Supports tunable thinking budget for difficult tasks.",
    ),
    "claude-3-opus-20240229": ModelConfig(
        "claude-3-opus-20240229", "anthropic", 200000, 0.015, 0.075, "powerful",
        display_name="Claude 3 Opus",
        cognitive_role="byok",
    ),
}

# Authoritative catalog instance
MODEL_CATALOG: dict[str, ModelConfig] = dict(DEFAULT_MODEL_CATALOG)

# Fallback provider chain in order of preference
DEFAULT_PROVIDER_FALLBACK_CHAIN = ["openai", "anthropic", "groq", "google"]

# Task complexity mapping — which tier to use for each agent task type
TASK_MODEL_MAP: dict[str, str] = {
    # Simple tasks — use fast models
    "email_classify": "fast",
    "email_draft": "fast",
    "reminder_check": "fast",
    "document_tag": "fast",
    "calendar_check": "fast",
    "intent_classify": "fast",
    "qa_validate": "fast",
    "adversarial_scan": "fast",
    # Moderate tasks — use balanced models
    "memory_extract": "balanced",
    "memory_merge": "balanced",
    "resume_generate": "balanced",
    "ats_score": "balanced",
    "job_search": "balanced",
    "document_summarize": "balanced",
    "entity_dedup": "balanced",
    # Complex tasks — use powerful models
    "cover_letter_generate": "powerful",
    "memory_consolidate": "powerful",
    "conflict_resolution": "powerful",
    "plan_generate": "powerful",
}

# Agent method → task_type mapping
AGENT_TASK_TYPE_MAP: dict[str, str] = {
    "organization": "document_tag",
    "memory": "memory_extract",
    "resume": "resume_generate",
    "ats": "ats_score",
    "job_search": "job_search",
    "application": "cover_letter_generate",
    "gmail": "email_classify",
    "scheduler": "calendar_check",
    "planning": "plan_generate",
    "research": "document_summarize",
    "career": "document_summarize",
    "learning": "document_summarize",
    "github": "document_summarize",
    "coding": "document_summarize",
    "reminder": "reminder_check",
    "analytics": "document_summarize",
    "recommendation": "document_summarize",
    "reflection": "memory_consolidate",
    "security": "adversarial_scan",
    "connector": "document_summarize",
    "plugin": "document_summarize",
    "drive": "document_tag",
    "workspace": "document_tag",
    "calendar": "calendar_check",
    "internship": "job_search",
    "document": "document_summarize",
    "pdf": "document_tag",
    "self_improvement": "qa_validate",
}


class ProviderCircuitBreaker:
    """Manages failure detection and circuit tripping per LLM provider."""

    def __init__(self, failure_threshold: int = 3, recovery_time_sec: float = 60.0):
        self.failure_threshold = failure_threshold
        self.recovery_time_sec = recovery_time_sec
        self.consecutive_failures: dict[str, int] = {}
        self.last_failure_time: dict[str, float] = {}

    def report_success(self, provider: str) -> None:
        """Reset failure counter on healthy request."""
        self.consecutive_failures[provider] = 0

    def report_failure(self, provider: str) -> None:
        """Record provider error and potentially trip circuit."""
        now = time.time()
        self.consecutive_failures[provider] = self.consecutive_failures.get(provider, 0) + 1
        self.last_failure_time[provider] = now
        logger.warning(
            "Provider %s failure count: %d (threshold: %d)",
            provider,
            self.consecutive_failures[provider],
            self.failure_threshold,
        )

    def is_available(self, provider: str) -> bool:
        """Check if provider circuit is closed (available) or half-open."""
        failures = self.consecutive_failures.get(provider, 0)
        if failures < self.failure_threshold:
            return True

        last_fail = self.last_failure_time.get(provider, 0.0)
        # Recovery period elapsed, allow probe (half-open)
        return (time.time() - last_fail) > self.recovery_time_sec


class ModelRouter:
    """Enterprise dynamic model router with circuit breakers and tenant policy overrides."""

    def __init__(self, default_provider: str = "openai"):
        self._default_provider = default_provider
        self._circuit_breaker = ProviderCircuitBreaker()
        self._cost_log: list[dict[str, Any]] = []
        self._tenant_policies: dict[str, dict[str, Any]] = {}

    @property
    def circuit_breaker(self) -> ProviderCircuitBreaker:
        return self._circuit_breaker

    def report_provider_success(self, provider: str) -> None:
        self._circuit_breaker.report_success(provider)

    def report_provider_failure(self, provider: str) -> None:
        self._circuit_breaker.report_failure(provider)

    def is_provider_available(self, provider: str) -> bool:
        return self._circuit_breaker.is_available(provider)

    def set_tenant_policy(self, tenant_id: str, policy: dict[str, Any]) -> None:
        """Set in-memory tenant model policy override."""
        self._tenant_policies[tenant_id] = policy

    async def sync_from_db(self, session: AsyncSession | None = None) -> int:
        """Synchronize active models and policies from PostgreSQL ModelProviderEntry."""
        try:
            from ..database import async_session_factory
            from ..models.registries import ModelProviderEntry

            async def _fetch(s: AsyncSession) -> list[ModelProviderEntry]:
                stmt = select(ModelProviderEntry).where(ModelProviderEntry.is_active.is_(True))
                res = await s.execute(stmt)
                return list(res.scalars().all())

            entries: list[ModelProviderEntry] = []
            if session:
                entries = await _fetch(session)
            else:
                async with async_session_factory() as s:
                    entries = await _fetch(s)

            synced_count = 0
            for entry in entries:
                existing = MODEL_CATALOG.get(entry.model_id) or DEFAULT_MODEL_CATALOG.get(entry.model_id)
                caps = entry.capabilities or {}
                supports_reasoning = bool(
                    caps["supports_reasoning_effort"]
                    if "supports_reasoning_effort" in caps
                    else (
                        existing.supports_reasoning_effort
                        if existing is not None
                        else infer_reasoning_effort_support(entry.model_id)
                    )
                )
                MODEL_CATALOG[entry.model_id] = ModelConfig(
                    name=entry.name,
                    provider=entry.provider,
                    max_tokens=entry.context_window,
                    cost_per_1k_input=entry.cost_per_1k_input,
                    cost_per_1k_output=entry.cost_per_1k_output,
                    tier=entry.tier,
                    health_status=entry.health_status,
                    is_active=entry.is_active,
                    display_name=caps.get("display_name") or (existing.display_name if existing else ""),
                    cognitive_role=caps.get("cognitive_role") or (existing.cognitive_role if existing else "system2"),
                    supports_reasoning_effort=supports_reasoning,
                    is_platform_managed=bool(
                        caps.get(
                            "is_platform_managed",
                            existing.is_platform_managed if existing else False,
                        )
                    ),
                    description=caps.get("description") or (existing.description if existing else ""),
                    metadata=caps,
                )
                synced_count += 1

            logger.info("Synchronized %d models from database registry", synced_count)
            return synced_count
        except Exception as exc:
            logger.debug("Database model sync skipped/fallback: %s", exc)
            return len(MODEL_CATALOG)

    def resolve_tier(
        self,
        task_type: str,
        force_tier: str | None = None,
        agent_name: str | None = None,
    ) -> str:
        """Determine required complexity tier."""
        if force_tier:
            return force_tier
        if task_type in TASK_MODEL_MAP:
            return TASK_MODEL_MAP[task_type]
        if agent_name and agent_name in AGENT_TASK_TYPE_MAP:
            return TASK_MODEL_MAP.get(AGENT_TASK_TYPE_MAP[agent_name], "balanced")
        return "balanced"

    def select_model(
        self,
        task_type: str,
        provider: str | None = None,
        force_tier: str | None = None,
        agent_name: str | None = None,
        workspace_id: str | None = None,
        tenant_id: str | None = None,
    ) -> ModelConfig:
        """Synchronously select the optimal model respecting health, fallback chain, and policies."""
        tier = self.resolve_tier(task_type, force_tier, agent_name)

        # 1. Check tenant policy restrictions
        allowed_providers = None
        if tenant_id and tenant_id in self._tenant_policies:
            policy = self._tenant_policies[tenant_id]
            allowed_providers = policy.get("allowed_providers")
            if not provider and policy.get("preferred_provider"):
                provider = policy["preferred_provider"]

        # 2. Determine target provider with circuit breaker check
        target_provider = provider or self._default_provider
        if not self.is_provider_available(target_provider):
            logger.warning("Provider %s is degraded/circuit-tripped, finding fallback", target_provider)
            # Find first available fallback in chain
            for fb in DEFAULT_PROVIDER_FALLBACK_CHAIN:
                if fb != target_provider and self.is_provider_available(fb):
                    if allowed_providers is None or fb in allowed_providers:
                        target_provider = fb
                        break

        # 3. Match model by provider + tier + active
        candidates = [
            m for m in MODEL_CATALOG.values()
            if m.is_active and m.health_status != "unhealthy"
        ]

        if allowed_providers:
            candidates = [m for m in candidates if m.provider in allowed_providers]

        # Best match: matching target provider and tier
        for model in candidates:
            if model.provider == target_provider and model.tier == tier:
                return model

        # Fallback 1: any model from target provider
        for model in candidates:
            if model.provider == target_provider:
                return model

        # Fallback 2: any model from another healthy provider matching tier
        for fb in DEFAULT_PROVIDER_FALLBACK_CHAIN:
            if self.is_provider_available(fb):
                for model in candidates:
                    if model.provider == fb and model.tier == tier:
                        return model

        # Fallback 3: any active candidate in the tier
        for model in candidates:
            if model.tier == tier:
                return model

        # Ultimate fallback: safe fast default
        if "gpt-4o-mini" in MODEL_CATALOG:
            return MODEL_CATALOG["gpt-4o-mini"]

        return list(MODEL_CATALOG.values())[0]

    async def select_model_dynamic(
        self,
        task_type: str,
        provider: str | None = None,
        force_tier: str | None = None,
        agent_name: str | None = None,
        workspace_id: str | None = None,
        tenant_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> ModelConfig:
        """Asynchronously select model querying database policies when available."""
        # Query DB policy if tenant_id or workspace_id is provided
        if tenant_id or workspace_id:
            try:
                from ..database import async_session_factory
                from ..models.registries import PolicyEntry

                async def _query_policy(s: AsyncSession) -> dict[str, Any] | None:
                    stmt = select(PolicyEntry).where(
                        PolicyEntry.scope == "model",
                        PolicyEntry.is_active.is_(True),
                    )
                    if tenant_id:
                        try:
                            t_uuid = uuid.UUID(tenant_id)
                            stmt = stmt.where((PolicyEntry.tenant_id == t_uuid) | (PolicyEntry.tenant_id.is_(None)))
                        except (ValueError, TypeError):
                            pass
                    res = await s.execute(stmt)
                    entry = res.scalars().first()
                    return entry.rules if entry else None

                rules = None
                if session:
                    rules = await _query_policy(session)
                else:
                    async with async_session_factory() as s:
                        rules = await _query_policy(s)

                if rules and tenant_id:
                    self._tenant_policies[tenant_id] = rules
            except Exception as exc:
                logger.debug("Model policy DB check skipped: %s", exc)

        return self.select_model(
            task_type=task_type,
            provider=provider,
            force_tier=force_tier,
            agent_name=agent_name,
            workspace_id=workspace_id,
            tenant_id=tenant_id,
        )

    def record_usage(
        self,
        agent_name: str,
        task_type: str,
        model: ModelConfig,
        input_tokens: int,
        output_tokens: int,
        latency_ms: float = 0.0,
    ) -> dict[str, Any]:
        """Record token usage and compute cost with audit precision."""
        cost = (
            (input_tokens / 1000.0) * model.cost_per_1k_input
            + (output_tokens / 1000.0) * model.cost_per_1k_output
        )
        record = {
            "timestamp": time.time(),
            "agent_name": agent_name,
            "task_type": task_type,
            "model": model.name,
            "provider": model.provider,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": round(cost, 6),
            "latency_ms": latency_ms,
        }
        self._cost_log.append(record)
        logger.info(
            "LLM usage: agent=%s model=%s in=%d out=%d cost=$%.6f",
            agent_name,
            model.name,
            input_tokens,
            output_tokens,
            cost,
        )
        return record

    def get_agent_summary(self, agent_name: str | None = None) -> dict[str, Any]:
        """Get aggregated cost/usage stats."""
        records = self._cost_log
        if agent_name:
            records = [r for r in records if r["agent_name"] == agent_name]

        if not records:
            return {"total_cost_usd": 0, "total_input_tokens": 0, "total_output_tokens": 0, "call_count": 0}

        return {
            "total_cost_usd": round(sum(r["cost_usd"] for r in records), 6),
            "total_input_tokens": sum(r["input_tokens"] for r in records),
            "total_output_tokens": sum(r["output_tokens"] for r in records),
            "call_count": len(records),
            "avg_latency_ms": round(sum(r["latency_ms"] for r in records) / len(records), 1),
        }

    def get_global_summary(self) -> dict[str, Any]:
        """Get global cost/usage across all agents."""
        return self.get_agent_summary(None)


# Singleton
model_router = ModelRouter()

# Curated chat model IDs exposed by default in GET /api/v1/agents/models.
# Additional user/workspace custom_models from provider_keys (OpenRouter,
# custom OpenAI-compatible endpoints, etc.) are merged dynamically.
_DEFAULT_CHAT_MODEL_IDS: tuple[str, ...] = (
    "gemma4:31b",
    "typesafe-ai/jev",
    "openai/gpt-oss-120b",
    "gemini-3.5-flash",
    "gemini-2.5-pro",
    "gpt-4o",
    "o3-mini",
    "claude-3-5-sonnet-20241022",
    "claude-3-7-sonnet-20250219",
)


async def build_model_catalog_payload(
    *,
    settings: Any,
    db: AsyncSession | None = None,
    user_id: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Build the unified live model matrix from the single registry plus BYOK keys."""
    ws_str = str(workspace_id) if workspace_id else None
    user_keys_by_provider: dict[str, dict[str, Any]] = {}
    custom_entries: list[dict[str, Any]] = []

    if db is not None and user_id:
        try:
            from .provider_key_service import provider_key_service

            rows = await provider_key_service.list_for_user(db, str(user_id), ws_str)
            # Workspace-scoped keys win over user-global keys for the same provider.
            for row in rows:
                if not row.is_active:
                    continue
                prov = row.provider.lower()
                is_ws = row.workspace_id is not None and str(row.workspace_id) == ws_str
                existing = user_keys_by_provider.get(prov)
                if existing is None or is_ws:
                    user_keys_by_provider[prov] = {
                        "has_key": True,
                        "source": "workspace" if is_ws else "user",
                        "base_url": row.base_url,
                        "custom_models": list(row.custom_models or []),
                    }
        except Exception as exc:
            logger.debug("build_model_catalog_payload: provider key lookup skipped: %s", exc)

    system_ready: dict[str, bool] = {
        "ollama": bool(getattr(settings, "ollama_api_key", None) or getattr(settings, "ollama_base_url", None)),
        "typesafe": bool(getattr(settings, "jev_api_key", None)),
        "groq": bool(
            getattr(settings, "groq_api_key", None)
            or (getattr(settings, "llm_provider", None) == "groq" and getattr(settings, "llm_api_key", None))
        ),
        "google": bool(getattr(settings, "gemini_api_key", None)),
        "openai": bool(getattr(settings, "openai_api_key", None)),
        "anthropic": bool(getattr(settings, "anthropic_api_key", None)),
        "openrouter": bool(getattr(settings, "openrouter_api_key", None)),
        "mistral": bool(getattr(settings, "mistral_api_key", None)),
    }

    default_id = "gemma4:31b"
    seen_ids: set[str] = set()
    models: list[dict[str, Any]] = []

    for model_id in _DEFAULT_CHAT_MODEL_IDS:
        cfg = MODEL_CATALOG.get(model_id)
        if not cfg:
            continue
        seen_ids.add(model_id)
        prov = cfg.provider
        has_sys = system_ready.get(prov, False)
        has_user = prov in user_keys_by_provider

        if cfg.cognitive_role == "byok":
            status = "ready" if (has_sys or has_user) else "byok_required"
            badge = "Active (BYOK)" if has_user else ("Platform ready" if has_sys else "BYOK required")
            desc = (
                cfg.description
                if (has_sys or has_user)
                else f"Requires your {prov.capitalize()} API key. Add it in Workspace Settings."
            )
            is_platform = has_sys and not has_user
        else:
            status = "ready" if (has_sys or has_user) else "degraded"
            badge = "Fast routing" if cfg.cognitive_role == "system1" else "Platform ready"
            desc = cfg.description
            is_platform = True

        models.append(
            {
                "id": cfg.name,
                "name": cfg.display_name or cfg.name,
                "provider": prov,
                "tier": cfg.tier,
                "maxTokens": cfg.max_tokens,
                "costPer1kInput": cfg.cost_per_1k_input,
                "costPer1kOutput": cfg.cost_per_1k_output,
                "status": status,
                "healthStatus": status,
                "health_status": status,
                "systemRole": cfg.cognitive_role,
                "cognitiveRole": cfg.cognitive_role,
                "supportsReasoningEffort": cfg.supports_reasoning_effort,
                "isPlatformManaged": is_platform,
                "isDefault": cfg.name == default_id,
                "isActive": cfg.name == default_id,
                "badge": badge,
                "description": desc,
            }
        )

    # Append user/workspace configured custom models (OpenRouter, custom Astra/OpenAI-compatible, etc.).
    for prov, meta in user_keys_by_provider.items():
        for mid in meta.get("custom_models") or []:
            if not mid or mid in seen_ids:
                continue
            seen_ids.add(mid)
            known = MODEL_CATALOG.get(mid)
            reasoning = infer_reasoning_effort_support(mid)
            label = "OpenRouter" if prov == "openrouter" else ("Custom" if prov == "custom" else f"{prov.capitalize()} BYOK")
            custom_entries.append(
                {
                    "id": mid,
                    "name": known.display_name if (known and known.display_name) else mid,
                    "provider": prov,
                    "tier": known.tier if known else "powerful",
                    "maxTokens": known.max_tokens if known else 128000,
                    "costPer1kInput": known.cost_per_1k_input if known else 0.0,
                    "costPer1kOutput": known.cost_per_1k_output if known else 0.0,
                    "status": "ready",
                    "healthStatus": "ready",
                    "health_status": "ready",
                    "systemRole": "byok",
                    "cognitiveRole": "byok",
                    "supportsReasoningEffort": reasoning,
                    "isPlatformManaged": False,
                    "isDefault": False,
                    "isActive": False,
                    "isCustom": True,
                    "badge": label,
                    "description": (
                        f"Configured via your {label} endpoint."
                        if prov == "custom"
                        else f"Configured via your {label} API key."
                    ),
                }
            )

    models.extend(custom_entries)

    return {
        "active_default": default_id,
        "default_model": default_id,
        "defaultModel": default_id,
        "models": models,
        "total": len(models),
        "platform_managed_count": sum(1 for m in models if m["isPlatformManaged"]),
        "byok_required_count": sum(1 for m in models if m["status"] == "byok_required"),
        "custom_count": len(custom_entries),
    }
