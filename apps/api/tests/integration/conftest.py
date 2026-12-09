import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import sqlalchemy.types as sa_types
from sqlalchemy.dialects.sqlite import JSON


class MockVector(sa_types.TypeDecorator):
    impl = sa_types.Text
    cache_ok = True
    def __init__(self, dim=None):
        super().__init__()


import pgvector.sqlalchemy

pgvector.sqlalchemy.Vector = MockVector

class MockArray(sa_types.JSON):
    def __init__(self, item_type=None, *args, **kwargs):
        super().__init__(*args, **kwargs)

import uuid


class MockUUID(sa_types.TypeDecorator):
    impl = sa_types.String
    cache_ok = True
    def __init__(self, as_uuid=True, *args, **kwargs):
        super().__init__(*args, **kwargs)
    def process_bind_param(self, value, dialect):
        if value is None: return None
        if isinstance(value, uuid.UUID): return str(value)
        if isinstance(value, str): return value
        return str(value)
    def process_result_value(self, value, dialect):
        if value is None: return None
        if isinstance(value, uuid.UUID): return value
        return uuid.UUID(value) if value else None

import sqlalchemy.dialects.postgresql

sqlalchemy.dialects.postgresql.JSONB = JSON
sqlalchemy.dialects.postgresql.ARRAY = MockArray
sqlalchemy.dialects.postgresql.UUID = MockUUID

import json
import sqlite3

sqlite3.register_adapter(uuid.UUID, lambda u: str(u))
sqlite3.register_adapter(dict, lambda d: __import__("json").dumps(d))
sqlite3.register_adapter(list, lambda l: __import__("json").dumps(l))

from datetime import UTC

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from httpx import ASGITransport, AsyncClient
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.exceptions import HTTPException as StarletteHTTPException

from api.config import settings
from api.database import Base, get_db
from api.middleware.auth import AuthMiddleware
from api.middleware.exception_handler import (
    generic_exception_handler,
    llm_provider_exception_handler,
    unified_exception_handler,
)
from api.services.llm_service import LLMProviderError
from api.services.memory_type_packs import CAREER_PACK_VERSION, CAREER_TYPES


def _build_test_app(db_session):
    from api.routers import (
        agents,
        analytics,
        applications,
        audit,
        auth,
        billing,
        chat,
        connectors,
        council,
        documents,
        events,
        health,
        iam,
        integrations,
        knowledge_graph,
        memory,
        notifications,
        opportunities,
        plugins,
        profile,
        recommendations,
        resumes,
        scheduler,
        search,
        workspaces,
    )

    test_app = FastAPI()

    test_app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    test_app.add_middleware(AuthMiddleware,
                            session_factory=async_sessionmaker(db_session.bind, expire_on_commit=False))
    test_app.add_exception_handler(StarletteHTTPException, unified_exception_handler)
    test_app.add_exception_handler(Exception, generic_exception_handler)
    # Mirrors main.py: a provider outage is 503, not 500.
    test_app.add_exception_handler(LLMProviderError, llm_provider_exception_handler)

    from api.infrastructure.metrics import MetricsMiddleware
    test_app.add_middleware(MetricsMiddleware)

    test_app.include_router(health.router, prefix="/health")
    test_app.include_router(auth.router, prefix="/api/v1/auth")
    test_app.include_router(workspaces.router, prefix="/api/v1/workspaces")
    test_app.include_router(memory.router, prefix="/api/v1/memories")
    test_app.include_router(agents.router, prefix="/api/v1/agents")
    test_app.include_router(events.router, prefix="/api/v1/events")
    test_app.include_router(search.router, prefix="/api/v1/search")
    test_app.include_router(integrations.router, prefix="/api/v1/integrations")
    test_app.include_router(billing.router, prefix="/api/v1/billing")
    test_app.include_router(documents.router, prefix="/api/v1/documents")
    test_app.include_router(resumes.router, prefix="/api/v1/resumes")
    test_app.include_router(applications.router, prefix="/api/v1/workspaces/{workspace_id}/applications")
    test_app.include_router(notifications.router, prefix="/api/v1/notifications")
    test_app.include_router(connectors.router, prefix="/api/v1/connectors")
    test_app.include_router(scheduler.router, prefix="/api/v1/scheduler")
    test_app.include_router(analytics.router, prefix="/api/v1/analytics")
    test_app.include_router(audit.router, prefix="/api/v1/audit")
    test_app.include_router(iam.router, prefix="/api/v1/iam")
    test_app.include_router(plugins.router, prefix="/api/v1/plugins")
    test_app.include_router(chat.router, prefix="/api/v1/chat")
    test_app.include_router(knowledge_graph.router, prefix="/api/v1/knowledge-graph")
    test_app.include_router(recommendations.router, prefix="/api/v1/recommendations")
    test_app.include_router(profile.router, prefix="/api/v1/profile")
    test_app.include_router(opportunities.router, prefix="/api/v1/opportunities")
    test_app.include_router(council.router, prefix="/api/v1/council")

    @test_app.get("/metrics")
    async def metrics():
        return Response(
            content=generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST
        )

    async def override_get_db():
        yield db_session

    test_app.dependency_overrides[get_db] = override_get_db

    return test_app


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "integration_test.db")


@pytest_asyncio.fixture
async def db_session(db_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _register_sqlite_functions(dbapi_connection, _connection_record):
        dbapi_connection.create_function("cosine_distance", 2, lambda a, b: 0.0)
        # PostgreSQL's set_config, as a no-op shim. The signup path sets
        # `app.lookup_slug` before it reads the tenant row (the row is behind
        # an RLS policy that admits a tenant only when the session names it),
        # and the tenant-status gate binds `app.tenant_id` before it reads
        # the status. SQLite has neither RLS nor set_config, so without this
        # shim every signup in this suite dies with "no such function:
        # set_config". Mirrors tests/conftest.py and tests/security/conftest.py.
        dbapi_connection.create_function("set_config", 3, lambda a, b, c: b)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

        raw_sql_queries = [
            "CREATE TABLE IF NOT EXISTS scheduled_jobs (id TEXT PRIMARY KEY, name TEXT, type TEXT, cron TEXT, method TEXT, url TEXT, event TEXT, payload TEXT, headers TEXT, status TEXT, tenant_id TEXT, last_run_at TIMESTAMP, next_run_at TIMESTAMP, created_at TIMESTAMP, updated_at TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS notification_templates (id TEXT PRIMARY KEY, name TEXT, subject TEXT, body TEXT, channel TEXT, created_at TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS notification_subscribers (id TEXT PRIMARY KEY, url TEXT, tenant_id TEXT, created_at TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS audit_events (id TEXT PRIMARY KEY, actor_id TEXT, action TEXT, resource TEXT, resource_id TEXT, tenant_id TEXT, metadata TEXT, created_at TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS analytics_events (id TEXT PRIMARY KEY, name TEXT, properties TEXT, tenant_id TEXT, user_id TEXT, created_at TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS job_executions (id TEXT PRIMARY KEY, job_id TEXT, status TEXT, created_at TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS iam_users (id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL, tenant_id TEXT NOT NULL, active INTEGER DEFAULT 1, created_at TIMESTAMP, updated_at TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS iam_user_roles (user_id TEXT NOT NULL, role_id TEXT NOT NULL, PRIMARY KEY (user_id, role_id))",
            "CREATE TABLE IF NOT EXISTS rbac_roles (id TEXT PRIMARY KEY, name TEXT NOT NULL, permissions TEXT DEFAULT '[]')",
            "DROP TABLE IF EXISTS usage_records",
            "CREATE TABLE IF NOT EXISTS usage_records (id TEXT PRIMARY KEY, tenant_id TEXT, user_id TEXT, metric TEXT, value REAL, timestamp TIMESTAMP, recorded_at TEXT, memories_created INTEGER DEFAULT 0, agents_run INTEGER DEFAULT 0, tokens_used INTEGER DEFAULT 0)",
        ]
        for q in raw_sql_queries:
            await conn.execute(text(q))

        # The career domain pack -- migrations 0068 + 0079's seed. `upgrade()`
        # returns early off PostgreSQL, so without this row the registry is
        # *empty*, and empty is not a fallback case: it means "no pack is active"
        # and rejects every memory type, so every memory write in this suite
        # fails. Full rationale in tests/conftest.py.
        #
        # The version is the current pack revision, not a literal: it is what
        # gets stamped on every memory as `type_pack_version`, so a row claiming
        # revision 1 while carrying revision 2's vocabulary is a false
        # provenance claim.
        await conn.execute(
            text(
                "INSERT INTO memory_type_packs "
                "(id, slug, version, label, types, is_active) "
                "VALUES (:id, 'career', :version, 'Career', :types, 1) "
                "ON CONFLICT (slug) DO NOTHING"
            ),
            {
                "id": str(uuid.uuid4()),
                "version": CAREER_PACK_VERSION,
                "types": json.dumps(list(CAREER_TYPES)),
            },
        )

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture
async def client(db_session):
    test_app = _build_test_app(db_session)
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest_asyncio.fixture
async def auth_headers(client: AsyncClient) -> dict:
    res = await client.post(
        "/api/v1/auth/signup",
        json={"email": "int-user@test.com", "password": "IntTest1234!"},
    )
    assert res.status_code == 201
    token = res.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def secondary_auth_headers(client: AsyncClient) -> dict:
    """A second user for isolation tests."""
    res = await client.post(
        "/api/v1/auth/signup",
        json={"email": "int-user-b@test.com", "password": "IntTest1234!"},
    )
    assert res.status_code == 201
    token = res.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture(autouse=True)
async def mock_llm(monkeypatch, request):
    if request.node.get_closest_marker("live_provider"):
        return
    from api.services.llm_service import LLMService

    # `_try_react_loop`'s `has_llm` guard checks SIX sources, not one:
    # `settings.llm_api_key`, `settings.ollama_api_key`,
    # `settings.groq_api_key`, and the `OLLAMA_API_KEY` / `GROQ_API_KEY` /
    # `OPENAI_API_KEY` environment variables. Clearing only
    # `settings.llm_api_key` leaves `has_llm` True on any machine whose
    # `.env` carries an Ollama key, so the ReAct ladder runs and the static
    # dispatch path (the one most tests assert against) is never reached.
    for _k in (
        "llm_api_key",
        "ollama_api_key",
        "groq_api_key",
        "openai_api_key",
        "anthropic_api_key",
        "gemini_api_key",
    ):
        if hasattr(settings, _k):
            monkeypatch.setattr(settings, _k, "")
    for _env in (
        "LLM_API_KEY",
        "OLLAMA_API_KEY",
        "GROQ_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
    ):
        monkeypatch.setenv(_env, "")

    # The TypeSafe AI Jev gateway is a separate provider from the LLM service
    # and `apps/api/.env` usually carries a `JEV_API_KEY`. Without this guard
    # a non-`live_provider` test makes a live network call to
    # `api.typesafe.ai`, so its result depends on the vendor's model of the
    # minute rather than on the code under test. Clearing the key leaves
    # `JevService` on its deterministic local fallback -- the same path CI
    # exercises, because CI sets no `JEV_API_KEY`.
    if hasattr(settings, "jev_api_key"):
        monkeypatch.setattr(settings, "jev_api_key", "")
    monkeypatch.setenv("JEV_API_KEY", "")
    try:
        from api.services.jev_service import jev_service

        monkeypatch.setattr(jev_service, "api_key", "")
    except Exception:
        pass

    fake_embedding = [0.1] * 1536

    async def fake_generate_embedding(self, text: str, *args, **kwargs) -> list[float]:
        return fake_embedding

    async def fake_generate_completion(
        self,
        messages: list[dict],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        *args,
        **kwargs,
    ) -> dict:
        return {"content": "Mock reply from test LLM", "role": "assistant"}

    async def fake_generate_completion_with_tools(self, messages: list[dict], tools: list[dict], model: str | None = None, temperature: float = 0.7, *args, **kwargs) -> dict:
        return {"content": "Mock tool reply", "role": "assistant", "tool_calls": [], "usage": {"input_tokens": 10, "output_tokens": 10}}

    async def fake_generate_completion_stream(self, messages: list[dict], model: str | None = None, temperature: float = 0.7, max_tokens: int = 4096, *args, **kwargs):
        yield {"type": "content", "text": "Mock stream"}
        yield {"type": "done", "finish_reason": "stop"}

    monkeypatch.setattr(LLMService, "generate_embedding", fake_generate_embedding)
    monkeypatch.setattr(LLMService, "generate_completion", fake_generate_completion)
    monkeypatch.setattr(LLMService, "generate_completion_with_tools", fake_generate_completion_with_tools)
    monkeypatch.setattr(LLMService, "generate_completion_stream", fake_generate_completion_stream, raising=False)


@pytest_asyncio.fixture(autouse=True)
async def mock_connector_test(monkeypatch):
    from api.services.connector_ext_service import ConnectorExtService

    async def fake_test_connection(self, connector_id, tenant_id=None, db=None, **kwargs):
        return {"status": "ok", "code": 200}

    monkeypatch.setattr(
        ConnectorExtService, "test_connection", fake_test_connection
    )


@pytest_asyncio.fixture(autouse=True)
async def fix_sqlite_timezone(monkeypatch):
    """Make refresh_token comparison work with SQLite (naive datetimes)."""
    import api.services.auth_service as auth_mod

    original_refresh = auth_mod.auth_service.refresh_token

    async def fixed_refresh(self, refresh_token, *args, db=None, **kwargs):
        from datetime import datetime
        try:
            return await original_refresh(refresh_token, *args, db=db, **kwargs)
        except TypeError as e:
            if "can't compare offset-naive and offset-aware" in str(e):
                from sqlalchemy import select

                from api.models.schema import AuthSession, User
                from api.schemas.auth import AuthResponse, PublicUser
                from api.services.auth_service import _token_digest

                # auth_sessions stores the SHA-256 digest of the credential,
                # never the credential itself.
                result = await db.execute(
                    select(AuthSession).where(
                        AuthSession.refresh_token == _token_digest(refresh_token)
                    )
                )
                session = result.scalar_one_or_none()
                if not session:
                    from fastapi import HTTPException
                    raise HTTPException(status_code=401, detail="Invalid refresh token")

                now = datetime.now(UTC)
                expires = session.expires_at
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=UTC)

                if session.status != "ACTIVE" or expires < now:
                    from fastapi import HTTPException
                    raise HTTPException(status_code=401, detail="Refresh token expired or invalid")

                user_result = await db.execute(select(User).where(User.id == session.user_id))
                user = user_result.scalar_one_or_none()
                if not user or user.status != "ACTIVE":
                    from fastapi import HTTPException
                    raise HTTPException(status_code=401, detail="User not found or inactive")

                session.status = "ROTATED"
                db.add(session)

                access_token, new_refresh_token = await self.issue_token(
                    str(user.id), user.email, db=db,
                )
                return AuthResponse(
                    access_token=access_token,
                    refresh_token=new_refresh_token,
                    user=PublicUser.model_validate(user),
                )
            raise

    monkeypatch.setattr(auth_mod.auth_service, "refresh_token", fixed_refresh.__get__(auth_mod.auth_service))
