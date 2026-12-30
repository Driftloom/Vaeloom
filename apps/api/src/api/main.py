import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

# NOTE (Loop 3): prometheus-fastapi-instrumentator (pfi 7.x) was removed.
# It crashed on FastAPI 0.141 routers (the P1-37 monkey-patch era) and its
# upgrade (8.x) demands starlette>=1.0, conflicting with the pinned stack.
# Observability now uses the hand-rolled MetricsMiddleware
# (infrastructure/metrics.py), which emits the exact series our dashboards
# and alerts query (http_requests_total, http_request_duration_seconds_*).
# Mirror api/config.py's alias resolution: DATABASE__URL is canonical, and
# DATABASE_URL (single underscore) is accepted when the canonical name is
# absent. Checking only the canonical name meant a SQLite URL given in the
# alias form skipped the type shims, and the app then failed to render its own
# JSONB/ARRAY/UUID columns.
from .config import _load_env_files as _preload_env_files

_preload_env_files()
_db_url = os.environ.get("DATABASE__URL") or os.environ.get("DATABASE_URL") or ""
if "sqlite" in _db_url:
    # Shared with scripts that import the ORM without importing this module
    # (see api/sqlite_compat.py). Must run before `api.models.schema`.
    from .sqlite_compat import install_sqlite_type_shims

    install_sqlite_type_shims()

from .config import settings, validate_settings
from .database import Base, engine
from .infrastructure.logging import (
    CorrelationIDMiddleware,
    RequestLoggingMiddleware,
    get_logger,
    setup_logging,
)
from .infrastructure.metrics import MetricsMiddleware as _MetricsMiddleware
from .infrastructure.opentelemetry import instrumement_fastapi, setup_opentelemetry
from .infrastructure.sentry import setup_sentry
from .middleware.api_version import APIVersionMiddleware
from .middleware.auth import AuthMiddleware
from .middleware.csrf import CSRFMiddleware, create_csrf_token
from .middleware.exception_handler import (
    PROBLEM_MEDIA_TYPE,
    generic_exception_handler,
    llm_provider_exception_handler,
    problem_envelope,
    unified_exception_handler,
    validation_exception_handler,
)
from .middleware.idempotency import IdempotencyMiddleware
from .middleware.ip_filter import IPAllowlistMiddleware
from .middleware.prompt_injection import PromptInjectionMiddleware
from .middleware.rate_limit import RateLimitMiddleware
from .middleware.security_headers import SecurityHeadersMiddleware
from .middleware.tenant import TenantMiddleware
from .middleware.tenant_rate_limit import TenantRateLimitMiddleware
from .routers import (
    admin_console,
    agents,
    analytics,
    anticipation,
    api_keys,
    applications,
    audit,
    auth,
    billing,
    capabilities,
    career,
    chat,
    cognition,
    connectors,
    conversations,
    council,
    documents,
    events,
    feature_flags,
    federation,
    gmail,
    health,
    iam,
    integrations,
    knowledge_graph,
    marketplace,
    memory,
    notifications,
    onboarding,
    opportunities,
    orchestrator,
    organizations,
    plugins,
    profile,
    provider_keys,
    realtime,
    recommendations,
    registries,
    resumes,
    scheduler,
    search,
    sovereignty,
    vault_sync,
    webhooks,
    workspaces,
)
from .routers import (
    temporal as temporal_router,
)
from .services.agent_costs import router as agent_costs_router
from .services.approval import router as approval_router
from .services.consent import router as consent_router
from .services.encryption import router as encryption_router
from .services.gdpr import router as gdpr_router
from .services.llm_service import LLMProviderError
from .services.scim import ScimError, scim_exception_handler
from .services.scim import router as scim_router

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_settings()
    setup_logging()
    setup_opentelemetry()
    logger.info("Starting Vaeloom Backend v%s (env=%s)", settings.service_version, settings.service_environment)
    # OP-RLS-01: DDL/boot migrations run on the owner engine when
    # DATABASE_MIGRATION__URL is configured; the runtime engine may be a
    # least-privilege non-BYPASSRLS role without DDL rights.
    from . import models  # noqa: F401
    from .database import get_migration_engine
    _ddl_engine = get_migration_engine() or engine
    async with _ddl_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    # Tables that exist only in the Alembic chain (consent_records,
    # scheduled_jobs, recommendations, ...) are owned by no SQLAlchemy model,
    # so `create_all` cannot make them. On PostgreSQL the chain runs; on
    # SQLite it is skipped (the chain is PostgreSQL-only), so they must be
    # created here or every endpoint that reads one answers 500.
    #
    # Apply to every SQLite engine in play: the runtime engine serves the
    # requests, the DDL engine may be a different file when
    # DATABASE_MIGRATION__URL points elsewhere.
    from .sqlite_schema import ensure_sqlite_tables

    for _candidate in {id(_ddl_engine): _ddl_engine, id(engine): engine}.values():
        if str(_candidate.url).startswith("sqlite"):
            await ensure_sqlite_tables(_candidate)
    # Run Alembic migrations (standard, replaces custom migration runner)
    try:
        import os

        from alembic.config import Config

        from alembic import command
        # Use absolute path to alembic.ini relative to this file
        # (main.py is at apps/api/src/api/main.py → 3 dirnames up = apps/api/)
        alembic_ini = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "alembic.ini")
        if not os.path.exists(alembic_ini):
            # Fallback: try relative to current working directory
            alembic_ini = "alembic.ini"
        alembic_cfg = Config(alembic_ini)
        alembic_dir = os.path.dirname(os.path.abspath(alembic_ini))
        alembic_cfg.set_main_option("script_location", os.path.join(alembic_dir, "alembic"))

        # The migration chain is PostgreSQL-only, and that is a long-standing
        # property rather than a bug: `0001_initial_schema.py` declares
        # `postgresql.JSONB` and `ARRAY` columns, which SQLite's compiler cannot
        # render, so `upgrade head` fails on any SQLite database with
        # "can't render element of type JSONB".
        #
        # SQLite is the dev and e2e database - `e2e/api-launcher.py` relies on it
        # and hand-creates the tables no model owns - and the schema comes from
        # `Base.metadata.create_all` above. So skip Alembic explicitly instead of
        # letting it fail: previously this path fell through to the custom runner
        # by accident, via a bare `except`, which is how the incompatibility stayed
        # invisible for so long.
        from .database import _migration_url, _target_url

        _turl = _target_url() or ""
        _is_sqlite = _turl.startswith("sqlite")

        if _is_sqlite:
            # Skipping Alembic, NOT startup. The rest of this lifespan still has
            # to run - notably the OP-RLS-01 role guard - so this deliberately
            # does not return.
            logger.info(
                "Migration target is SQLite; skipping Alembic (the chain is "
                "PostgreSQL-only) and relying on create_all + the custom runner."
            )
            await _run_custom_migrations()
            logger.info("Database tables verified and migrations applied")
        else:
            # Point alembic at the migration (owner) URL when configured; env.py
            # prefers VAELOOM_TARGET_URL over everything else.
            #
            # An operator-supplied VAELOOM_TARGET_URL must win. The previous code
            # assigned unconditionally, so because `DATABASE_MIGRATION__URL` is
            # present in the local `.env`, it overwrote an explicit
            # VAELOOM_TARGET_URL and migrations ran against the managed instance
            # even when DATABASE__URL had been pointed at a local SQLite file.
            # That is DDL against a database the developer did not select.
            _murl = _migration_url()
            _prev_target = os.environ.get("VAELOOM_TARGET_URL")
            _explicit_target = _prev_target is not None and _prev_target.strip() != ""
            if _murl and not _explicit_target:
                os.environ["VAELOOM_TARGET_URL"] = _murl
            elif _murl and _explicit_target:
                logger.info(
                    "VAELOOM_TARGET_URL is set explicitly; not overriding it with "
                    "DATABASE_MIGRATION__URL. Migrations will run against the "
                    "explicit target."
                )
            try:
                command.upgrade(alembic_cfg, "head")
            finally:
                if _murl:
                    if _prev_target is None:
                        os.environ.pop("VAELOOM_TARGET_URL", None)
                    else:
                        os.environ["VAELOOM_TARGET_URL"] = _prev_target
            logger.info("Alembic migrations applied successfully")
    except FileNotFoundError as e:
        logger.warning(f"Alembic config not found, using custom runner: {e}")
        await _run_custom_migrations()
    except Exception as e:
        # A failed migration is fatal, and previously was not.
        #
        # On PostgreSQL a migration runs in one transaction, so a failure rolls
        # the whole attempt back: the database is left at the last version that
        # did apply, which may be far behind `head`. Continuing into the custom
        # runner and then starting up means the process serves traffic against a
        # schema that is silently out of date, and `alembic_version` claims a
        # revision the database does not actually have.
        #
        # The concrete case this was found by: `0057` could not apply, and the
        # chain skipped the RLS policies for two tables that no migration ever
        # created - while the run still reported success.
        #
        # Refusing to start is the only outcome that cannot mislead. An operator
        # sees the migration error and fixes the schema; a half-applied schema
        # serving live requests is far worse than a container that will not boot.
        logger.error("Alembic migration FAILED - refusing to start: %s", e, exc_info=True)
        raise
    logger.info("Database tables verified and migrations applied")
    # OP-RLS-01 startup guard: the runtime role must not bypass RLS outside
    # local development. Local warns (devs may still use owner URLs); every
    # other environment fails fast with an actionable error.
    try:
        from .database import check_runtime_role

        _role = await check_runtime_role()
        if _role.get("bypassrls") is True:
            _msg = (
                f"runtime DB role '{_role.get('role')}' has BYPASSRLS — RLS is "
                "non-enforcing for app traffic. Set DATABASE__URL to a "
                "least-privilege role (e.g. vaeloom_app) and "
                "DATABASE_MIGRATION__URL to the owner URL."
            )
            if settings.service_environment != "local":
                raise RuntimeError(_msg)
            logger.warning("RLS NOT ENFORCING (local dev bypass): %s", _msg)
        else:
            logger.info("RLS runtime role check: %s", _role)
    except RuntimeError:
        raise
    except Exception as e:
        logger.warning("RLS runtime role check skipped: %s", e)
    # ── Start background daemon (cron + daily watchers) ──────────────
    try:
        from .infrastructure.background_daemon import (
            start_background_daemon,
            stop_background_daemon,
        )
        start_background_daemon()
        logger.info("Background daemon started")
    except Exception as e:
        logger.warning(f"Background daemon failed to start (non-fatal): {e}")

    # ── Provider registry (ADR-037) — pluggable native providers ──
    try:
        from .integrations.registry import provider_registry

        count = provider_registry.discover_and_register()
        logger.info(f"Provider registry ready: {count} providers")
    except Exception as e:
        logger.warning(f"Provider registry failed (non-fatal): {e}")

    # ── MCP bridge warm-up (fire-and-forget, never blocks boot) ──────
    import asyncio as _asyncio

    def _spawn_mcp_warmup():
        async def _warm():
            try:
                from sqlalchemy import select as _select

                from .database import async_session_factory, scoped_session
                from .models.schema import Connector
                from .services.mcp_client_service import mcp_client_service
            except Exception as e:
                logger.warning("MCP warm-up imports failed (non-fatal): %s", e)
                return

            async with async_session_factory() as session:
                rows = await session.execute(_select(Connector).where(Connector.type == "mcp"))
                connectors = list(rows.scalars())
            for c in connectors:
                try:
                    async with scoped_session(workspace_id=str(c.workspace_id), tenant_id=str(c.tenant_id) if getattr(c, "tenant_id", None) else None, require=False) as ws_session:
                        names = await mcp_client_service.bridge_connector_tools(c.id, c.workspace_id, ws_session)
                    logger.info("MCP bridge ready: %s → %d tools", c.name, len(names))
                except Exception as e:  # noqa: BLE001 - one bad server must not block others
                    logger.warning("MCP bridge skipped for %s: %s", c.name, e)

        return _asyncio.create_task(_warm())

    _mcp_task = None
    try:
        _mcp_task = _spawn_mcp_warmup()
    except Exception as e:
        logger.warning(f"MCP bridge warm-up failed to schedule (non-fatal): {e}")
    # ── Temporal client warm-up (fail-open when disabled) ──────────────
    _temporal_task = None
    try:
        from .temporal.client import get_temporal_client

        if getattr(settings, "temporal_enabled", False):
            _temporal_task = _asyncio.create_task(get_temporal_client())
    except Exception as e:
        logger.warning(f"Temporal warm-up failed to schedule (non-fatal): {e}")

    # ── Enterprise Registries Bootstrapping (Phase 1 / R-04) ────────
    try:
        from .services.registry_seeder import seed_registries
        await seed_registries()
        logger.info("Dynamic registries successfully seeded and verified in database")
    except Exception as e:
        logger.warning("Dynamic registry seeding skipped or non-fatal error: %s", e)

    # ── Model Router DB Synchronization (Phase 5 / R-04) ───────────
    try:
        from .services.model_router import model_router
        await model_router.sync_from_db()
        logger.info("Model router synchronized with DB registry")
    except Exception as e:
        logger.warning("Model router DB sync skipped: %s", e)

    yield
    # ── Stop background daemon ──────────────────────────────────────
    for _task in (_mcp_task, _temporal_task):
        if _task is not None and not _task.done():
            _task.cancel()
            try:
                await _task
            except (_asyncio.CancelledError, Exception):
                pass
    try:
        from .infrastructure.background_daemon import stop_background_daemon
        stop_background_daemon()
    except Exception:
        pass
    await engine.dispose()
    _mig_engine = get_migration_engine()
    if _mig_engine is not None:
        await _mig_engine.dispose()
    # EV-10: Close persistent LLM HTTP client
    try:
        from .services.llm_service import llm_service
        await llm_service.close()
    except Exception:
        pass
    logger.info("Backend shutdown complete")


async def _run_custom_migrations():
    """Fallback: run custom migration runner for backward compatibility."""
    try:
        from .migrations import run_migrations as custom_run_migrations
        await custom_run_migrations(engine)
        logger.info("Custom migrations applied successfully")
    except Exception as e2:
        logger.warning(f"Custom migration runner also failed: {e2}")


setup_sentry()

from .middleware.body_size_limit import BodySizeLimitMiddleware

app = FastAPI(
    title="Vaeloom Backend",
    version=settings.service_version,
    lifespan=lifespan,
)

# IDEM-SCOPE-01: idempotency must execute AFTER Auth+Tenant (added before
# them: Starlette runs last-added first) so replays are authenticated and
# tenant/workspace/actor-scoped. Running before auth would serve stored
# responses to unauthenticated callers.
app.add_middleware(IdempotencyMiddleware)
# Tenant must be inner than Auth (added before Auth so Auth outer) — fixes RLS never-set bug (audit CRITICAL 2026-08-21)
#
# A6 tenant budget: must run AFTER Auth+Tenant (so tenant/user are known) but
# before the router. Starlette runs last-added first, so it is added BEFORE
# TenantMiddleware and AuthMiddleware. The outer RateLimitMiddleware stays the
# outermost flood guard; this one is the per-tenant ceiling.
app.add_middleware(
    TenantRateLimitMiddleware,
    redis_url=settings.rate_limit_redis_url or settings.redis__url or None,
    window_seconds=settings.rate_limit_window,
    api_key_limit=settings.api_key_rate_limit,
)
app.add_middleware(TenantMiddleware)
app.add_middleware(AuthMiddleware)
app.add_middleware(CSRFMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(CorrelationIDMiddleware)
app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(APIVersionMiddleware)
app.add_middleware(PromptInjectionMiddleware)
# Guard against DoS via oversized request bodies (FIND-SEC-020). Outer to PromptInjection to prevent unbounded RAM buffering.
app.add_middleware(
    BodySizeLimitMiddleware,
    max_bytes=getattr(settings, "max_request_body_bytes", 25 * 1024 * 1024),
)
# RateLimit must run outer to Auth/Tenant/DB to throttle incoming floods before expensive crypto verification and DB queries.
# It keys every bucket by client address: it runs before Auth, so a presented
# credential is not an identity yet (T6/L-53/N3).
app.add_middleware(
    RateLimitMiddleware,
    requests_per_minute=settings.rate_limit_requests,
    window_seconds=settings.rate_limit_window,
    redis_url=settings.rate_limit_redis_url or settings.redis__url or None,
)
# IP allowlist always mounted (ADR-031) — no-op when empty, enforce when configured
app.add_middleware(IPAllowlistMiddleware, allowlist_raw=settings.ip_allowlist or "")
# Metrics second-outermost (just inside CORS): counts every response,
# including middleware denials (401/403/429) that inner positions miss.
app.add_middleware(_MetricsMiddleware)
# CORS must be outermost (last added) so OPTIONS preflight is handled first
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-Correlation-ID", "X-Requested-With", "X-Tenant-ID", "X-Workspace-ID", "X-CSRF-Token"],
)

app.add_exception_handler(StarletteHTTPException, unified_exception_handler)
app.add_exception_handler(ScimError, scim_exception_handler)
app.add_exception_handler(Exception, generic_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
# Provider-down is not a bug: llm_service raises LLMProviderError from ~30
# sites (missing key, connection refused, upstream 5xx, empty embedding) and
# every one of them is a 503, not a 500. Registering once here keeps the
# mapping central. LLMTransientError subclasses LLMProviderError, so a
# retryable upstream 429/5xx lands on the same 503.
app.add_exception_handler(LLMProviderError, llm_provider_exception_handler)


from .temporal.client import TemporalUnavailableError as _TemporalUnavailableError  # noqa: E402


@app.exception_handler(_TemporalUnavailableError)
async def _temporal_unavailable_handler(request: Request, exc: _TemporalUnavailableError):
    # Fail-closed: durability was requested but Temporal is unreachable — refuse,
    # do not silently fall back to a non-durable run.
    return JSONResponse(
        status_code=503,
        media_type=PROBLEM_MEDIA_TYPE,
        content=problem_envelope(
            503,
            "Temporal service unavailable — durable execution refused",
            str(exc),
            request=request,
        ),
    )

@app.get("/csrf-token", tags=["security"])
async def get_csrf_token():
    token, cookie_value = create_csrf_token()
    response = JSONResponse({"csrf_token": token})
    # Zero-trust: cookie is HttpOnly + SameSite=Strict (binding only). The SPA sends
    # the double-submit value from the JSON body ({csrf_token}), never by parsing
    # the cookie — see apps/web/src/lib/csrf.ts. XSS can no longer steal the token.
    # Secure is env-conditional so http://localhost dev still receives the cookie
    # (localhost is a secure context in modern browsers; set Secure always in prod).
    response.set_cookie(
        key="csrf_token",
        value=cookie_value,
        max_age=3600,
        secure=settings.service_environment != "local",
        httponly=True,
        samesite="strict",
    )
    return response


# ── Observability (re-enabled per ADR-011) ──────────────────────────
# Hand-rolled Prometheus middleware (no pfi dependency — see import note).
# Emits http_requests_total{method,path,status} +
# http_request_duration_seconds_{bucket,sum,count}; dashboards/alerts query
# exactly these series. The OTel FastAPI instrumentation below is separate
# (tracing) and stays.


@app.get("/", include_in_schema=False)
async def _service_root() -> dict[str, str]:
    payload: dict[str, str] = {
        "service": settings.service_name,
        "status": "ok",
        "version": settings.service_version,
        "health": "/health",
        "message": "Vaeloom API is running. Sign in through the web app.",
    }
    frontend_url = os.environ.get("FRONTEND_URL", "").strip().rstrip("/")
    if frontend_url:
        payload["web"] = frontend_url
    return payload


@app.get("/metrics", tags=["observability"])
async def _prometheus_metrics():
    from fastapi.responses import PlainTextResponse
    from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)

try:
    instrumement_fastapi(app)
except Exception as e:
    logger.warning("OTel FastAPI instrumentation failed to load: %s", e)


def _safe_include(router, prefix, tags):
    # FINDING-024: a single misbehaving router must not abort application boot.
    try:
        app.include_router(router, prefix=prefix, tags=tags)
    except Exception as exc:  # pragma: no cover - boot resilience
        logger.warning("Skipping router %s (%s) due to error: %s", tags, prefix, exc)


_safe_include(encryption_router, "/api/v1", ["security"])
_safe_include(health.router, "/health", ["health"])
_safe_include(auth.router, "/api/v1/auth", ["auth"])
_safe_include(workspaces.router, "/api/v1/workspaces", ["workspaces"])
# Conversations cannot share the bare `/api/v1/workspaces` prefix: workspaces.router
# already owns `""` and `/{workspace_id}` there, and FastAPI matches routes in
# registration order, so conversation GETs would resolve to the workspace route.
# Anchoring `{workspace_id}` in the prefix yields the identical public paths with
# no collision. Same shape as the applications router below.
_safe_include(conversations.router, "/api/v1/workspaces/{workspace_id}/conversations", ["conversations"])
_safe_include(memory.router, "/api/v1/memories", ["memory"])
_safe_include(agents.router, "/api/v1/agents", ["agents"])
_safe_include(events.router, "/api/v1/events", ["events"])
_safe_include(search.router, "/api/v1/search", ["search"])
_safe_include(integrations.router, "/api/v1/integrations", ["integrations"])
_safe_include(documents.router, "/api/v1/documents", ["documents"])
_safe_include(resumes.router, "/api/v1/resumes", ["resumes"])
_safe_include(applications.router, "/api/v1/workspaces/{workspace_id}/applications", ["applications"])
_safe_include(notifications.router, "/api/v1/notifications", ["notifications"])
_safe_include(connectors.router, "/api/v1/connectors", ["connectors"])
_safe_include(capabilities.router, "/api/v1/capabilities", ["capabilities"])
_safe_include(scheduler.router, "/api/v1/scheduler", ["scheduler"])
_safe_include(chat.router, "/api/v1/chat", ["chat"])
_safe_include(knowledge_graph.router, "/api/v1/knowledge-graph", ["knowledge-graph"])
_safe_include(gdpr_router, "/api/v1", ["gdpr"])
_safe_include(consent_router, "/api/v1", ["consent"])
_safe_include(approval_router, "/api/v1", ["approvals"])
_safe_include(agent_costs_router, "/api/v1", ["agents"])
_safe_include(gmail.router, "/api/v1", ["gmail"])
_safe_include(provider_keys.router, "/api/v1/provider-keys", ["provider-keys"])
_safe_include(api_keys.router, "/api/v1/api-keys", ["api-keys"])
_safe_include(temporal_router.router, "/api/v1/temporal", ["temporal"])
_safe_include(profile.router, "/api/v1/profile", ["profile"])
_safe_include(opportunities.router, "/api/v1/opportunities", ["opportunities"])
_safe_include(council.router, "/api/v1/council", ["council"])
_safe_include(cognition.router, "/api/v1/cognition", ["cognition"])
_safe_include(sovereignty.router, "/api/v1/sovereignty", ["sovereignty"])
_safe_include(anticipation.router, "/api/v1/anticipation", ["anticipation"])
_safe_include(federation.router, "/api/v1/federation", ["federation"])
_safe_include(realtime.router, "/api/v1/realtime", ["realtime"])
_safe_include(organizations.router, "/api/v1/organizations", ["organizations"])
_safe_include(marketplace.router, "/api/v1/marketplace", ["marketplace"])
_safe_include(onboarding.router, "/api/v1/onboarding", ["onboarding"])
_safe_include(career.router, "/api/v1", ["career"])
_safe_include(orchestrator.router, "/api/v1/orchestrator", ["orchestrator"])
_safe_include(registries.router, "/api/v1", ["registries"])
_safe_include(vault_sync.router, "/api/v1/vault-sync", ["vault-sync"])


# ── Enterprise routes (CF-06 / R6) ──────────────────────────────────
# Out of MVP scope. Mounted only when explicitly enabled via
# `enterprise_routes_enabled=true` (default off in MVP builds).
if settings.enterprise_routes_enabled:
    _safe_include(billing.router, "/api/v1/billing", ["billing"])
    _safe_include(plugins.router, "/api/v1/plugins", ["plugins"])
    _safe_include(analytics.router, "/api/v1/analytics", ["analytics"])
    _safe_include(audit.router, "/api/v1/audit", ["audit"])
    _safe_include(iam.router, "/api/v1/iam", ["iam"])
    _safe_include(recommendations.router, "/api/v1/recommendations", ["recommendations"])
    _safe_include(webhooks.router, "/api/v1/webhooks", ["webhooks"])
    _safe_include(admin_console.router, "", ["admin"])
    _safe_include(scim_router, "/scim", ["scim"])
    _safe_include(feature_flags.router, "/api/v1/feature-flags", ["feature-flags"])
