"""Embedding backfill for pre-fix vectorless memory rows.

Rows written before ``build_memory`` embedded carry ``embedding IS NULL``
and are invisible to vector search. The backfill script must embed exactly
the eligible rows through the same best-effort path new writes use, publish
each vector to the index primary search reads, leave already-embedded and
deleted/archived/superseded rows untouched, clear the column again when
publication fails so the row stays retryable, and write nothing in dry-run
mode.

The RLS scope diagnostics and URL normalization preconditions are pinned
here too; the SQLite test fixture exercises the dialect-safe plain re-read
path, while PostgreSQL-specific `FOR UPDATE` compilation is covered by the
script's ``is_postgres`` branch.
"""

import hashlib
import importlib.util
import pathlib
import uuid
from datetime import UTC, datetime

import pytest

from api.models.schema import Memory
from api.services.llm_service import LLMService
from api.services.memory_service import build_memory

_SCRIPT = (
    pathlib.Path(__file__).parent.parent / "scripts" / "backfill_memory_embeddings.py"
)
_spec = importlib.util.spec_from_file_location("backfill_memory_embeddings", _SCRIPT)
backfill_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backfill_mod)


def _stats(
    *,
    scanned: int = 0,
    updated: int = 0,
    skipped_no_vector: int = 0,
    skipped_publish_failed: int = 0,
    skipped_ineligible: int = 0,
) -> dict[str, int]:
    return {
        "scanned": scanned,
        "updated": updated,
        "skipped_no_vector": skipped_no_vector,
        "skipped_publish_failed": skipped_publish_failed,
        "skipped_ineligible": skipped_ineligible,
    }


@pytest.fixture
def provider_calls(monkeypatch):
    calls: list[str] = []

    async def fake(self, text, **kwargs):
        calls.append(text)
        return [0.3] * 1536

    monkeypatch.setattr(LLMService, "generate_embedding", fake)
    return calls


def _ids():
    return {
        "user_id": str(uuid.uuid4()),
        "workspace_id": str(uuid.uuid4()),
        "tenant_id": str(uuid.uuid4()),
        "id": uuid.uuid4(),
    }


class _FakeVectorStore:
    def __init__(self):
        self.upserts: list = []

    async def upsert(self, records, session=None):
        self.upserts.extend(records)


@pytest.fixture
def fake_vector_store(monkeypatch):
    store = _FakeVectorStore()
    monkeypatch.setattr(
        "api.infrastructure.vector_store.get_vector_store", lambda: store
    )
    return store


async def _seed_vectorless(db_session, **overrides):
    kwargs = {
        "memory_type": "project",
        "domain": "test",
        "status": "active",
        "title": "Vectorless row",
        "content": "body that needs a vector",
        "embedding": None,  # explicit None: builder respects it, no embed
    }
    kwargs.update(overrides)
    kwargs.setdefault(
        "content_hash",
        hashlib.sha256(str(kwargs.get("content", "")).encode()).hexdigest(),
    )
    ids = _ids()
    for key in ("user_id", "workspace_id", "tenant_id", "id"):
        if key in kwargs:
            ids[key] = kwargs.pop(key)
    # build_memory returns a transient row; the caller persists it.
    memory = await build_memory(db_session, **kwargs, **ids)
    db_session.add(memory)
    await db_session.flush()
    await db_session.commit()
    return memory


async def test_backfill_embeds_vectorless_rows(
    db_session, provider_calls, fake_vector_store
):
    seeded = await _seed_vectorless(db_session)
    assert seeded.embedding is None

    stats = await backfill_mod.backfill_memory_embeddings(db_session)

    assert stats == _stats(scanned=1, updated=1)
    assert provider_calls == ["body that needs a vector"]
    refreshed = await db_session.get(Memory, seeded.id)
    await db_session.refresh(refreshed)
    assert refreshed.embedding is not None
    assert len(fake_vector_store.upserts) == 1
    assert fake_vector_store.upserts[0].id == str(seeded.id)
    assert fake_vector_store.upserts[0].vector == [0.3] * 1536


async def test_backfill_dry_run_writes_nothing(
    db_session, provider_calls, fake_vector_store
):
    seeded = await _seed_vectorless(db_session)

    stats = await backfill_mod.backfill_memory_embeddings(db_session, dry_run=True)

    assert stats == _stats(scanned=1)
    assert provider_calls == []
    refreshed = await db_session.get(Memory, seeded.id)
    await db_session.refresh(refreshed)
    assert refreshed.embedding is None
    assert fake_vector_store.upserts == []


async def test_backfill_skips_embedded_and_superseded(db_session, provider_calls):
    # Already embedded: builder embeds it (provider called once at seed).
    embedded = await build_memory(
        db_session,
        memory_type="project",
        domain="test",
        status="active",
        title="Already embedded",
        content="has a vector",
        content_hash=hashlib.sha256(b"has a vector").hexdigest(),
        **_ids(),
    )
    db_session.add(embedded)
    await db_session.flush()
    # Superseded without a vector: history, not search surface.
    await _seed_vectorless(db_session, status="superseded", title="Old row")
    await db_session.commit()
    assert provider_calls == ["has a vector"]

    stats = await backfill_mod.backfill_memory_embeddings(db_session)

    assert stats == _stats()
    assert provider_calls == ["has a vector"]


async def test_backfill_counts_provider_failures_as_no_vector(
    db_session, monkeypatch, fake_vector_store
):
    seeded = await _seed_vectorless(db_session)

    async def boom(self, text, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(LLMService, "generate_embedding", boom)

    stats = await backfill_mod.backfill_memory_embeddings(db_session)

    assert stats == _stats(scanned=1, skipped_no_vector=1)
    refreshed = await db_session.get(Memory, seeded.id)
    await db_session.refresh(refreshed)
    assert refreshed.embedding is None
    assert fake_vector_store.upserts == []


async def test_backfill_skips_deleted_and_archived_rows(
    db_session, provider_calls, fake_vector_store
):
    # Deleted/archived rows: text must not be re-sent to the provider, and the
    # republished vector would steal top_k slots from live rows in search.
    await _seed_vectorless(
        db_session,
        status="active",
        title="Soft-deleted",
        deleted_at=datetime.now(UTC),
    )
    await _seed_vectorless(db_session, status="deleted", title="Deleted")
    await _seed_vectorless(db_session, status="archived", title="Archived")

    stats = await backfill_mod.backfill_memory_embeddings(db_session)

    assert stats == _stats()
    assert provider_calls == []
    assert fake_vector_store.upserts == []


async def test_backfill_publish_failure_clears_column_and_is_retryable(
    db_session, provider_calls, monkeypatch, fake_vector_store
):
    seeded = await _seed_vectorless(db_session)
    from api.services import memory_service as memory_service_module

    real_publish = memory_service_module.publish_memory_vector

    async def failing_publish(db, memory):
        return False

    monkeypatch.setattr(
        memory_service_module, "publish_memory_vector", failing_publish
    )

    first = await backfill_mod.backfill_memory_embeddings(db_session)

    assert first == _stats(scanned=1, skipped_publish_failed=1)
    assert fake_vector_store.upserts == []
    refreshed = await db_session.get(Memory, seeded.id)
    await db_session.refresh(refreshed)
    assert refreshed.embedding is None, "publish failure must leave row retryable"

    # The next run picks the row up again once publishing recovers.
    monkeypatch.setattr(memory_service_module, "publish_memory_vector", real_publish)
    second = await backfill_mod.backfill_memory_embeddings(db_session)

    assert second == _stats(scanned=1, updated=1)
    assert len(provider_calls) == 2
    assert len(fake_vector_store.upserts) == 1
    assert fake_vector_store.upserts[0].id == str(seeded.id)


async def test_backfill_skips_row_that_became_ineligible_before_locked_reread(
    db_session, provider_calls, fake_vector_store, monkeypatch
):
    seeded = await _seed_vectorless(db_session)
    row_id = seeded.id
    calls = {"count": 0}

    async def mutate_after_selection(
        db, tenant_id=None, workspace_id=None, user_id=None
    ):
        calls["count"] += 1
        if calls["count"] == 2:
            row = await db.get(Memory, row_id)
            row.status = "archived"
            await db.commit()

    monkeypatch.setattr(
        "api.middleware.tenant.set_rls_session_vars", mutate_after_selection
    )

    stats = await backfill_mod.backfill_memory_embeddings(
        db_session,
        tenant_id=str(seeded.tenant_id),
        workspace_id=str(seeded.workspace_id),
    )

    assert calls["count"] == 2
    assert stats == _stats(scanned=1, skipped_ineligible=1)
    assert provider_calls == [], "deleted text must not reach the provider"
    assert fake_vector_store.upserts == []
    refreshed = await db_session.get(Memory, row_id)
    await db_session.refresh(refreshed)
    assert refreshed.status == "archived"
    assert refreshed.embedding is None


async def test_backfill_explicit_scope_filters_rows_without_rls(
    db_session, provider_calls, fake_vector_store
):
    first = await _seed_vectorless(
        db_session,
        title="First scope",
        content="alpha body",
        tenant_id=str(uuid.uuid4()),
        workspace_id=str(uuid.uuid4()),
    )
    second = await _seed_vectorless(
        db_session,
        title="Other workspace",
        content="beta body",
        tenant_id=str(uuid.uuid4()),
        workspace_id=str(uuid.uuid4()),
    )

    stats = await backfill_mod.backfill_memory_embeddings(
        db_session,
        tenant_id=str(first.tenant_id),
        workspace_id=str(first.workspace_id),
    )

    assert stats == _stats(scanned=1, updated=1)
    assert provider_calls == ["alpha body"]
    refreshed_first = await db_session.get(Memory, first.id)
    refreshed_second = await db_session.get(Memory, second.id)
    await db_session.refresh(refreshed_first)
    await db_session.refresh(refreshed_second)
    assert refreshed_first.embedding is not None
    assert refreshed_second.embedding is None
    assert [rec.id for rec in fake_vector_store.upserts] == [str(first.id)]


class _Result:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class _ScopeSession:
    def __init__(self, row=None, exc=None):
        self._row = row
        self._exc = exc
        self.calls = 0

    async def execute(self, stmt, params=None):
        self.calls += 1
        if self._exc is not None:
            raise self._exc
        return _Result(self._row)


async def test_assert_scope_applied_fails_when_gucs_are_missing():
    tenant = uuid.uuid4()
    workspace = uuid.uuid4()
    db = _ScopeSession(row=(False, True, None, None))

    with pytest.raises(RuntimeError, match="RLS scope was not applied"):
        await backfill_mod._assert_scope_applied(
            db,
            is_postgres=True,
            tenant_uuid=tenant,
            workspace_uuid=workspace,
        )

    assert db.calls == 1


async def test_assert_scope_applied_accepts_matching_gucs():
    tenant = uuid.uuid4()
    workspace = uuid.uuid4()
    db = _ScopeSession(row=(False, True, str(tenant), str(workspace)))

    await backfill_mod._assert_scope_applied(
        db,
        is_postgres=True,
        tenant_uuid=tenant,
        workspace_uuid=workspace,
    )


async def test_assert_scope_applied_ignores_bypass_or_non_forced_rls():
    tenant = uuid.uuid4()
    workspace = uuid.uuid4()

    await backfill_mod._assert_scope_applied(
        _ScopeSession(row=(True, True, None, None)),
        is_postgres=True,
        tenant_uuid=tenant,
        workspace_uuid=workspace,
    )
    await backfill_mod._assert_scope_applied(
        _ScopeSession(row=(False, False, None, None)),
        is_postgres=True,
        tenant_uuid=tenant,
        workspace_uuid=workspace,
    )
    sqlite_db = _ScopeSession()
    await backfill_mod._assert_scope_applied(
        sqlite_db,
        is_postgres=False,
        tenant_uuid=tenant,
        workspace_uuid=workspace,
    )
    assert sqlite_db.calls == 0


class _AsyncContext:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _ScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _TargetSession:
    def __init__(self, owner=None, exc=None):
        self._owner = owner
        self._exc = exc

    def begin_nested(self):
        return _AsyncContext()

    async def execute(self, stmt, params=None):
        if self._exc is not None:
            raise self._exc
        return _ScalarResult(self._owner)


async def test_assert_scope_target_validates_workspace_tenant_pair(caplog):
    tenant = uuid.uuid4()
    workspace = uuid.uuid4()

    await backfill_mod._assert_scope_target(
        _TargetSession(owner=str(tenant)),
        is_postgres=True,
        tenant_uuid=tenant,
        workspace_uuid=workspace,
    )

    with pytest.raises(RuntimeError, match="was not found"):
        await backfill_mod._assert_scope_target(
            _TargetSession(owner=None),
            is_postgres=True,
            tenant_uuid=tenant,
            workspace_uuid=workspace,
        )

    with pytest.raises(RuntimeError, match="scope mismatch"):
        await backfill_mod._assert_scope_target(
            _TargetSession(owner=str(uuid.uuid4())),
            is_postgres=True,
            tenant_uuid=tenant,
            workspace_uuid=workspace,
        )

    # Older databases without the helper keep the GUC + predicate checks.
    with caplog.at_level("WARNING"):
        await backfill_mod._assert_scope_target(
            _TargetSession(exc=RuntimeError("no function")),
            is_postgres=True,
            tenant_uuid=tenant,
            workspace_uuid=workspace,
        )
    assert "app_tenant_for_workspace" in caplog.text


async def test_backfill_requires_explicit_scope_on_postgresql():
    class _Dialect:
        name = "postgresql"

    class _Bind:
        dialect = _Dialect()

    class _FakePgSession:
        def get_bind(self):
            return _Bind()

    with pytest.raises(ValueError, match="requires both tenant_id and workspace_id"):
        await backfill_mod.backfill_memory_embeddings(_FakePgSession())


class _CapturedEngine(Exception):
    pass


async def test_main_normalizes_postgresql_url_before_engine_creation(monkeypatch):
    monkeypatch.setenv(
        "DATABASE__URL", "postgresql://u:p@localhost:5432/db?sslmode=require"
    )
    captured: dict[str, str] = {}

    def fake_create_async_engine(url, **kwargs):
        captured["url"] = url
        raise _CapturedEngine

    monkeypatch.setattr(backfill_mod, "create_async_engine", fake_create_async_engine)

    with pytest.raises(_CapturedEngine):
        await backfill_mod._main_async(
            dry_run=False,
            limit=None,
            tenant_id=str(uuid.uuid4()),
            workspace_id=str(uuid.uuid4()),
        )

    assert (
        captured["url"]
        == "postgresql+asyncpg://u:p@localhost:5432/db?ssl=require"
    )


async def test_main_falls_back_to_sqlite_when_url_is_unset(monkeypatch):
    import api.config as config_mod

    monkeypatch.delenv("DATABASE__URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(config_mod.settings, "database__url", "")
    captured: dict[str, str] = {}

    def fake_create_async_engine(url, **kwargs):
        captured["url"] = url
        raise _CapturedEngine

    monkeypatch.setattr(backfill_mod, "create_async_engine", fake_create_async_engine)

    with pytest.raises(_CapturedEngine):
        await backfill_mod._main_async(dry_run=True, limit=None)

    assert captured["url"] == "sqlite+aiosqlite:///./dev.db"


async def test_main_refuses_unscoped_postgresql(monkeypatch):
    monkeypatch.setenv("DATABASE__URL", "postgresql://u:p@localhost:5432/db")

    with pytest.raises(SystemExit) as excinfo:
        await backfill_mod._main_async(dry_run=True, limit=None)

    assert "requires --tenant-id AND --workspace-id" in str(excinfo.value)


async def test_main_refuses_remote_writes_without_opt_in(monkeypatch):
    monkeypatch.setenv(
        "DATABASE__URL", "postgresql://u:p@db.example.com:5432/vaeloom"
    )
    monkeypatch.delenv("ALLOW_REMOTE_BACKFILL", raising=False)

    with pytest.raises(SystemExit) as excinfo:
        await backfill_mod._main_async(
            dry_run=False,
            limit=None,
            tenant_id=str(uuid.uuid4()),
            workspace_id=str(uuid.uuid4()),
        )

    assert "non-local database" in str(excinfo.value)


async def test_backfill_local_guard(db_session):
    assert backfill_mod._is_local_database("sqlite+aiosqlite:///./dev.db") is True
    assert backfill_mod._is_local_database("postgresql+asyncpg://u:p@localhost:5432/db") is True
    assert backfill_mod._is_local_database("postgresql+asyncpg://u:p@db.internal.example/db") is False
