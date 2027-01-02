import json
import os
from pathlib import Path
from typing import Any, Literal


def _env_file_candidates() -> list[Path]:
    """Environment files considered at import time, in precedence order.

    Includes the repository-root `.env` resolved from this file rather than
    only from the current working directory. `make setup` writes the root
    `.env`, while `make dev-be` starts the API with cwd `apps/api`, which
    previously missed the root file entirely.
    """
    config_path = Path(__file__).resolve()
    config_parents = config_path.parents
    # Repo checkout: <root>/apps/api/src/api/config.py -> parents[4] is <root>.
    # Container: /app/api/config.py -> only three parents, fall back to /app.
    repo_root = (
        config_parents[4]
        if len(config_parents) > 4
        else config_path.parent.parent
    )
    return [
        Path(".env"),
        Path("apps/api/.env"),
        config_path.parent.parent.parent / ".env",
        repo_root / ".env",
    ]


def _load_env_files() -> None:
    try:
        from dotenv import load_dotenv

        # Resolve candidate paths inside the guard: Temporal's workflow sandbox
        # blocks Path.resolve() at import time when config is imported indirectly.
        candidates = _env_file_candidates()
    except Exception:
        return

    seen: set[Path] = set()
    for env_path in candidates:
        try:
            resolved = env_path.resolve()
        except Exception:
            resolved = env_path
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            if env_path.exists():
                load_dotenv(env_path, override=False)
        except Exception:
            continue


_load_env_files()

from pydantic import field_validator
from pydantic_settings import BaseSettings

from .infrastructure.secrets import SecretManager


def normalize_database_url(url: Any) -> Any:
    """Normalize a database URL for SQLAlchemy's asyncpg driver.

    Shared by ``Settings``, Alembic, the boot-migration helpers and the
    backfill script. ``postgresql://`` becomes ``postgresql+asyncpg://`` (the
    async engine cannot use the default psycopg dialect), and libpq's
    ``sslmode=`` is rewritten to asyncpg's ``ssl=`` — asyncpg rejects
    ``sslmode`` as an unexpected keyword argument. Non-string values pass
    through unchanged so Pydantic can report its usual type error.
    """
    if not isinstance(url, str):
        return url
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]
    if "sslmode=" in url:
        url = url.replace("sslmode=", "ssl=")
    return url


class Settings(BaseSettings):
    service_name: str = "vaeloom-api"
    service_version: str = "0.2.0"
    service_environment: str = "local"

    database__url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/vaeloom"
    # SQL echo follows the environment by default (on in `local`, off everywhere
    # else). Set DATABASE__ECHO=false to keep local startup output readable —
    # `pnpm demo` does, because the ORM emits several hundred lines per boot.
    database__echo: bool | None = None
    redis__url: str = "redis://localhost:6379/0"
    # OP-RLS-01: owner/migrator connection used ONLY for DDL + boot
    # migrations (create_all, alembic) and for the startup role guard.
    # When set, the runtime engine (database__url) must be a least-privilege
    # non-BYPASSRLS role (e.g. vaeloom_app). When unset, current behavior is
    # preserved (runtime engine also runs DDL) for SQLite/local workflows.
    database_migration__url: str = ""
    database_replica_url: str = ""

    @field_validator(
        "database__url", "database_migration__url", "database_replica_url", mode="before"
    )
    @classmethod
    def _normalize_database_url_fields(cls, v: Any) -> Any:
        return normalize_database_url(v)

    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_token_ttl: int = 3600
    jwt_refresh_token_ttl: int = 2592000

    encryption_key: str = ""

    llm_provider: Literal["anthropic", "openai", "groq", "google", "openrouter", "mistral", "cohere", "azure", "ollama", "custom"] = "groq"
    llm_api_key: str = ""
    llm_model: str = "openai/gpt-oss-120b"
    gemini_api_key: str = ""
    groq_api_key: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    openrouter_api_key: str = ""
    mistral_api_key: str = ""
    ollama_base_url: str = "https://ollama.com"
    ollama_api_key: str = ""
    embedding_model: str = "gemini-embedding-2"

    # System 1: TypeSafe AI Jev Fast Decision Engine (Vercel AI Gateway / OpenRouter)
    jev_api_key: str = ""
    jev_gateway_url: str = "https://ai-gateway.vercel.sh/v1"
    jev_model: str = "typesafe-ai/jev-latest"
    jev_provider: Literal["vercel", "openrouter", "mock"] = "vercel"

    google_client_id: str = ""
    google_client_secret: str = ""
    google_refresh_token: str = ""
    google_calendar_id: str = "primary"

    ms_graph_client_id: str = ""
    ms_graph_client_secret: str = ""
    ms_graph_refresh_token: str = ""
    ms_graph_tenant_id: str = "common"

    job_board_api_url: str = ""
    job_board_api_key: str = ""
    github_token: str = ""

    # Algolia Cloud Instant Search
    algolia_app_id: str = ""
    algolia_admin_api_key: str = ""
    algolia_search_key: str = ""
    algolia_index_prefix: str = "vaeloom"

    # Qdrant Cloud Vector Store
    qdrant_url: str = ""
    qdrant_api_key: str = ""
    vector_store: str = "pgvector"

    sso_providers: dict[str, Any] = {}
    supabase_url: str = ""
    supabase_jwt_secret: str = ""
    supabase_anon_key: str = ""

    @field_validator("sso_providers", mode="before")
    @classmethod
    def parse_sso_providers(cls, v: Any) -> dict[str, Any]:
        if isinstance(v, str):
            return json.loads(v)
        return v or {}

    allowed_origins: list[str] = ["http://localhost:3000", "http://localhost:5173", "http://127.0.0.1:3000"]
    log_level: str = "INFO"
    log_format: str = ""
    sentry_dsn: str = ""
    sentry_traces_sample_rate: float = 0.0

    rate_limit_redis_url: str = ""
    rate_limit_requests: int = 60
    rate_limit_window: int = 60
    api_key_rate_limit: int = 500

    profile_avatar_max_bytes: int = 5 * 1024 * 1024  # 5MB

    # Consequential HTTP idempotency (middleware/idempotency.py): when True,
    # a storage lookup failure BEFORE the side effect executes returns 503
    # instead of passing through (fail-closed). Store failures AFTER the side
    # effect already ran cannot be un-executed; those always pass the original
    # response through but tag it `Idempotency-Stored: false` so callers know
    # replay protection is not durable. Default True (fail-closed) — zero-trust:
    # replayed consequential writes must never double-execute. Set
    # IDEMPOTENCY_FAIL_CLOSED=false only for local debugging.
    idempotency_fail_closed: bool = True

    storage_endpoint: str = "http://localhost:9000"
    storage_access_key: str = ""
    storage_secret_key: str = ""
    storage_bucket: str = "vaeloom"
    storage_region: str = "us-east-1"

    # Antivirus scanner daemon (ClamAV) / static fallback configuration
    antivirus_provider: Literal["clamav", "static", "disabled"] = "static"
    antivirus_required: bool = False
    clamav_host: str = "localhost"
    clamav_port: int = 3310
    clamav_timeout_seconds: float = 3.0

    # WCAG 1.2.2 automated video captioning / transcription pipeline
    transcription_enabled: bool = False
    transcription_provider: Literal["mock", "whisper", "disabled"] = "mock"
    whisper_api_url: str = ""
    # Object-storage mirror on document upload — opt-in per temporal_enabled
    # precedent. When True, upload PUTs bytes to storage/{ws}/{doc}/{file}
    # and records raw_storage_key (converges upload path with pipeline
    # DocumentVersion storage keys). Fail-open when storage is unreachable.
    # Keep False in local/.env.example for offline tests; enable in prod.
    storage_mirror_enabled: bool = False

    ip_allowlist: str = ""
    trusted_proxies: str = ""
    # Data retention (services/retention.py): JSON list of {max_age_days, action,
    # resource_type}. Default purges ephemeral operational data so workspaces are
    # never retain-forever by accident; audit_events are intentionally NOT in the
    # default (compliance retention is set explicitly per deployment).
    retention_policies: str = '[{"max_age_days": 90, "action": "delete", "resource_type": "events"}, {"max_age_days": 180, "action": "delete", "resource_type": "agent_executions"}, {"max_age_days": 365, "action": "delete", "resource_type": "usage_records"}, {"max_age_days": 30, "action": "delete", "resource_type": "sessions"}]'

    db_pool_size: int = 20
    db_max_overflow: int = 10

    agent_timeout_seconds: int = 120
    agent_circuit_failure_threshold: int = 3
    agent_circuit_recovery_timeout: float = 30.0
    # ── Phase B per-run hard ceilings (§13). These bound every run even when
    # the workspace daily budget is 0.0 (unlimited) — a run is never unbounded.
    agent_max_iterations_per_run: int = 3
    agent_max_tool_calls_per_run: int = 12
    agent_max_tokens_per_run: int = 12000
    agent_max_cost_per_run_usd: float = 0.50
    agent_max_duration_s: float = 120.0
    agent_max_graph_replans: int = 2
    # JSON string or dict: {"memory": {"failure_threshold": 5, "recovery_timeout": 15}, ...}
    agent_circuit_config: dict[str, dict[str, Any]] | str = {}

    @field_validator("agent_circuit_config", mode="before")
    @classmethod
    def parse_circuit_config(cls, v: Any) -> dict[str, Any]:
        if isinstance(v, str):
            if not v.strip():
                return {}
            return json.loads(v)
        return v or {}

    @field_validator("agent_kill_switches", mode="before")
    @classmethod
    def parse_kill_switches(cls, v: Any) -> dict[str, bool]:
        if isinstance(v, str):
            if not v.strip():
                return {}
            return json.loads(v)
        return v or {}

    prompt_injection_check: bool = True
    prompt_dir: str = ""
    mvp_scope_enforced: bool = True
    enterprise_routes_enabled: bool = False
    # ReAct (LLM-driven dynamic tool calling) — opt-in per ADR-033.
    # Static dispatch is the deterministic primary path. Enable via
    # AGENT_REACT_ENABLED=1 (set in prod overlay; keep 0 in local/.env.example
    # for determinism and offline tests). When True but LLM_API_KEY missing,
    # _try_react_loop gracefully falls back to static, so ON is safe.
    # Convergence (ADR-037): both tiers now share executor audit/timeout.
    agent_react_enabled: bool = True
    # Agentic scale-safety ceilings (Wave 1, 2026-09-06).
    # Max ReAct tool-calling rounds per loop invocation (replaces hardcoded 3).
    agent_max_react_rounds: int = 5
    # Default daily USD spend budget per workspace enforced on the loop path.
    # 0.0 = disabled (no budget → unlimited, backward compatible).
    agent_default_daily_budget_usd: float = 0.0
    # Browser/scraping tools (browse_job_page etc.) — network-heavy fetches are
    # quota-limited per workspace (sliding hour window).
    browser_tools_enabled: bool = True
    scrape_quota_per_hour: int = 20
    # execute_code_sandbox runs a host subprocess behind a substring
    # blacklist -- it is NOT an OS/container sandbox (FM-10). Default OFF;
    # enable only where the API process itself is disposable/isolated.
    code_execution_enabled: bool = False

    # ── Temporal durable execution (ADR-038) ──────────────────────────
    temporal_enabled: bool = False
    temporal_host: str = "localhost:7233"
    temporal_namespace: str = "default"
    temporal_task_queue_ingest: str = "vaeloom-ingest-q"
    temporal_task_queue_agent: str = "vaeloom-agent-q"
    temporal_task_queue_connectors: str = "vaeloom-connectors-q"
    temporal_task_queue_schedules: str = "vaeloom-schedules-q"
    temporal_task_queue_approvals: str = "vaeloom-approvals-q"
    temporal_task_queue_documents: str = "vaeloom-documents-q"
    temporal_task_queue_memory: str = "vaeloom-memory-q"
    temporal_task_queue_events: str = "vaeloom-events-q"
    temporal_api_key: str = ""  # for Temporal Cloud; empty = self-hosted mTLS/none
    temporal_tls: bool = False

    # ── Trigger.dev durable workflows & task execution ────────────────
    trigger_api_key: str = ""
    trigger_secret_key: str = ""
    trigger_api_url: str = "https://api.trigger.dev"
    trigger_project_id: str = ""
    background_engine: str = "auto"  # "trigger", "bullmq", or "auto"
    composio_api_key: str = ""

    # ── LangGraph agent reasoning (ADR-039) — topology only (Temporal owns durability) ──
    # Controlled via LANGGRAPH_ENABLED flag; safe default False. Production must never
    # accidentally activate incomplete graph. Graph runs inside DurableAgentRunActivity.
    langgraph_enabled: bool = False
    langgraph_version: str = "v1"
    langgraph_shadow_mode: bool = False
    langgraph_agent_run_percent: int = 0  # 0=no percent limit (graph for all when enabled), 100=graph, 1-99 hash-gated (mirrors activity)
    langgraph_checkpoint_backend: str = "memory"  # memory|postgres|redis (memory = MemorySaver)
    langgraph_max_messages: int = 20
    langgraph_max_state_bytes: int = 20480
    # Enterprise StateGraph dynamic execution engine (Phase 7 / R-03)
    stategraph_execution_enabled: bool = False

    # ── CONT-P12 Agent/Model/Retrieval kill switches & lineage (ADR-040..043) ──
    agent_kill_switches: dict[str, bool] = {}  # {"memory": false, "retrieval": false}
    agent_shadow_enabled: bool = False  # WS-12.1 shadow compare 8->28 agents
    agent_shadow_percent: int = 0  # 0-100 percent via request_id hash
    retrieval_hybrid_enabled: bool = True  # WS-12.2: ILIKE + pgvector + KG + tsvector
    retrieval_provenance_required: bool = True  # WS-12.2 lineage
    eval_shadow_enabled: bool = False
    model_lineage_enabled: bool = True  # WS-12.3 cost/lineage
    ai_bill_of_materials_enabled: bool = True

    # ── Transactional outbox relay (ADR-045, slice 1) ──────────────────
    # Default OFF: publish_due_events() no-ops unless enabled. Real broker
    # publish + publisher rewiring + background loop = Loop 2.
    outbox_relay_enabled: bool = False

    model_config = {"env_prefix": "", "case_sensitive": False}

    def __init__(self, **kwargs):
        secret_manager = kwargs.pop("secret_manager", None)
        # Convenience alias: DATABASE_URL (single underscore) → database__url.
        # Pydantic-settings reads DATABASE__URL (double); accept the common
        # single-underscore form so `cp .env.example .env` works as documented.
        if "database__url" not in kwargs and not os.environ.get("DATABASE__URL"):
            single = os.environ.get("DATABASE_URL", "")
            if single:
                kwargs["database__url"] = single
        if "redis__url" not in kwargs and not os.environ.get("REDIS__URL"):
            single_redis = os.environ.get("REDIS_URL", "")
            if single_redis:
                kwargs["redis__url"] = single_redis
        if "supabase_url" not in kwargs and not os.environ.get("SUPABASE_URL"):
            su_alias = os.environ.get("NEXT_PUBLIC_SUPABASE_URL", "")
            if su_alias:
                kwargs["supabase_url"] = su_alias
        if "supabase_anon_key" not in kwargs and not os.environ.get("SUPABASE_ANON_KEY"):
            sk_alias = os.environ.get("NEXT_PUBLIC_SUPABASE_ANON_KEY", "")
            if sk_alias:
                kwargs["supabase_anon_key"] = sk_alias
        super().__init__(**kwargs)
        # Supabase aliases (NEXT_PUBLIC_SUPABASE_* from frontend env)
        if not self.supabase_url:
            alias = os.environ.get("NEXT_PUBLIC_SUPABASE_URL") or os.environ.get("SUPABASE_URL") or ""
            if alias:
                object.__setattr__(self, "supabase_url", alias)
        if not self.supabase_anon_key:
            alias = os.environ.get("NEXT_PUBLIC_SUPABASE_ANON_KEY") or os.environ.get("SUPABASE_ANON_KEY") or ""
            if alias:
                object.__setattr__(self, "supabase_anon_key", alias)
        # Alias: MICROSOFT_* → MS_GRAPH_* (both accepted)
        if not self.ms_graph_client_id:
            alias = os.environ.get("MICROSOFT_CLIENT_ID") or os.environ.get("MICROSOFT_GRAPH_CLIENT_ID") or ""
            if alias:
                object.__setattr__(self, "ms_graph_client_id", alias)
        if not self.ms_graph_client_secret:
            alias = os.environ.get("MICROSOFT_CLIENT_SECRET") or os.environ.get("MICROSOFT_GRAPH_CLIENT_SECRET") or ""
            if alias:
                object.__setattr__(self, "ms_graph_client_secret", alias)
        if not self.ms_graph_refresh_token:
            alias = os.environ.get("MICROSOFT_REFRESH_TOKEN") or os.environ.get("MICROSOFT_GRAPH_REFRESH_TOKEN") or ""
            if alias:
                object.__setattr__(self, "ms_graph_refresh_token", alias)
        if not self.ms_graph_tenant_id or self.ms_graph_tenant_id == "common":
            alias = os.environ.get("MICROSOFT_TENANT_ID") or os.environ.get("MS_TENANT_ID") or ""
            if alias:
                object.__setattr__(self, "ms_graph_tenant_id", alias)
        # Auto-wire Infisical when INFISICAL_ENABLED (fixes dead code 2026-08-21)
        if secret_manager is None and os.environ.get("INFISICAL_ENABLED", "").lower() in ("1", "true", "yes"):
            try:
                from .infrastructure.secrets import get_secret_manager

                secret_manager = get_secret_manager()
            except Exception:
                secret_manager = None
        if secret_manager is not None:
            self._resolve_from_secret_manager(secret_manager)

    def _resolve_from_secret_manager(self, sm: SecretManager) -> None:
        """Fill gaps from the secret manager, never overrule the environment.

        An explicitly supplied value is the operator stating an intent — most
        often "run against this database, not the shared one". A secret manager
        that silently replaces it is a data-safety bug, not a convenience: it
        means a developer who sets `DATABASE__URL=sqlite+aiosqlite:///./local.db`
        to avoid touching anything shared will instead have migrations applied to
        the managed production instance at boot, because the override happens
        after Pydantic has already read the environment.

        `model_fields_set` is the authoritative record of what was provided
        explicitly (init kwargs or environment variable), so it is used to decide
        what the secret manager is still allowed to contribute.
        """
        secret_keys = {
            "jwt_secret": sm.get_secret("JWT_SECRET"),
            "llm_api_key": sm.get_secret("LLM_API_KEY"),
            "encryption_key": sm.get_secret("ENCRYPTION_KEY"),
            "storage_access_key": sm.get_secret("STORAGE_ACCESS_KEY"),
            "storage_secret_key": sm.get_secret("STORAGE_SECRET_KEY"),
            "database__url": sm.get_secret("DATABASE_URL"),
        }
        explicitly_set = self.model_fields_set
        for attr, value in secret_keys.items():
            if value is None:
                continue
            if attr in explicitly_set:
                # Operator (or .env) already decided. Log nothing secret; just
                # leave it alone.
                continue
            if attr == "database__url":
                # object.__setattr__ bypasses Pydantic validation, so apply the
                # same normalization the field validator would have.
                value = normalize_database_url(value)
            object.__setattr__(self, attr, value)


settings = Settings()


def validate_settings() -> dict[str, list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    if not settings.jwt_secret:
        errors.append("JWT_SECRET must be set — refusing to start with empty/missing secret")
    elif len(settings.jwt_secret) < 32:
        msg = "JWT_SECRET must be at least 32 characters (got %d) — refusing to start in all environments" % len(settings.jwt_secret)
        errors.append(msg)
    elif settings.jwt_secret.lower().strip() in {"secret", "changeme", "change-me", "change-me-in-production", "dev-only", "super-secret", "password", "test", "123456", "mock-key", "test-secret", "test-jwt-secret", "dev-service-auth-secret-not-for-prod-32chars"} or "changeme" in settings.jwt_secret.lower() or "change-me" in settings.jwt_secret.lower() or "mock-key" in settings.jwt_secret.lower():
        errors.append("JWT_SECRET is a known weak/default value — refusing to start")

    # The values shipped in .env.example are real, working secrets for zero-friction
    # local setup — which is exactly why they must be unusable anywhere else. They
    # are published in a tracked file, so a deployed instance running them would
    # sign tokens with a secret every reader of the repo already has. The denylist
    # above could never catch this by shape: these values are >=32 chars and look
    # nothing like "changeme". Match them exactly, and only outside `local`.
    if settings.service_environment != "local":
        for _published in ("vaeloom-local-auth-secret-key-32chars-minimum!!",):
            if settings.jwt_secret == _published:
                errors.append(
                    "JWT_SECRET is the published .env.example value - refusing to start "
                    "outside `local` (generate one: openssl rand -hex 32)"
                )
        for _published_enc in ("MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=",):
            if settings.encryption_key == _published_enc:
                errors.append(
                    "ENCRYPTION_KEY is the published .env.example value - refusing to start "
                    "outside `local` (generate one: openssl rand -base64 32)"
                )

    if not settings.storage_secret_key and settings.service_environment != "local":
        errors.append("STORAGE_SECRET_KEY must be set in non-local environments")

    if not settings.database__url:
        errors.append("DATABASE_URL must be set")

    if len(settings.encryption_key) < 32:
        errors.append("ENCRYPTION_KEY must be set and at least 32 characters long")

    if not settings.llm_api_key:
        warnings.append("LLM_API_KEY is not set — LLM features will fail at runtime")

    infisical_enabled = os.environ.get("INFISICAL_ENABLED", "").lower() in ("1", "true", "yes")
    if infisical_enabled:
        if not os.environ.get("INFISICAL_CLIENT_ID"):
            errors.append("INFISICAL_CLIENT_ID is required when INFISICAL_ENABLED is true")
        if not os.environ.get("INFISICAL_CLIENT_SECRET"):
            errors.append("INFISICAL_CLIENT_SECRET is required when INFISICAL_ENABLED is true")

    if not settings.redis__url:
        warnings.append("REDIS_URL is not set — will use in-memory fallback")
    # Zero-trust enterprise: per-process memory buckets give attackers N×limit
    # on N workers. Non-local envs MUST point at shared Redis so limits are
    # global. main.py wires it into RateLimitMiddleware (fail-open on outage).
    if not settings.rate_limit_redis_url:
        msg = "RATE_LIMIT_REDIS_URL is not set — rate limiting falls back to per-process memory"
        if settings.service_environment != "local":
            errors.append(msg + " — refusing to start in non-local (set shared Redis)")
        else:
            warnings.append(msg + " — allowed in local only")

    search_configured = bool(
        getattr(settings, "algolia_app_id", "") or os.environ.get("ALGOLIA_APP_ID") or os.environ.get("MEILISEARCH_URL")
    )
    if not search_configured:
        warnings.append("Search service (ALGOLIA_APP_ID / MEILISEARCH_URL) is not set — search will use database fallback")

    qdrant_url = getattr(settings, "qdrant_url", "") or os.environ.get("QDRANT_URL")
    if not qdrant_url:
        warnings.append("QDRANT_URL is not set — vector search will use in-process/pgvector fallback")

    if not settings.storage_endpoint or "localhost" in settings.storage_endpoint:
        warnings.append("STORAGE_ENDPOINT is set to localhost — verify this is intentional for non-production")

    if settings.temporal_enabled and not settings.temporal_host:
        errors.append("TEMPORAL_HOST must be set when TEMPORAL_ENABLED is true")

    if settings.service_environment != "local":
        localhost_origins = [o for o in settings.allowed_origins if "localhost" in o]
        if localhost_origins:
            errors.append(f"CORS allowed_origins contains localhost in non-local env: {localhost_origins} — set ALLOWED_ORIGINS")

    if errors:
        raise RuntimeError(
            "Startup validation failed:\n" + "\n".join(f"  - {e}" for e in errors)
        )

    return {"errors": errors, "warnings": warnings}
