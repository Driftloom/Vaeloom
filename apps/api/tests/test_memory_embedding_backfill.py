"""Embedding backfill for pre-fix vectorless memory rows (Sprint 3).

Rows written before ``build_memory`` embedded carry ``embedding IS NULL``
and are invisible to vector search. The backfill script must embed exactly
those rows through the same best-effort path new writes use, leave
already-embedded and superseded rows untouched, and write nothing in
dry-run mode.
"""

import hashlib
import importlib.util
import pathlib
import uuid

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
        hashlib.sha256(kwargs.get("content", "").encode()).hexdigest(),
    )
    # build_memory returns a transient row; the caller persists it.
    memory = await build_memory(db_session, **kwargs, **_ids())
    db_session.add(memory)
    await db_session.flush()
    await db_session.commit()
    return memory


async def test_backfill_embeds_vectorless_rows(db_session, provider_calls, fake_vector_store):
    seeded = await _seed_vectorless(db_session)
    assert seeded.embedding is None

    stats = await backfill_mod.backfill_memory_embeddings(db_session)

    assert stats == {"scanned": 1, "updated": 1, "skipped": 0, "unpublished": 0}
    assert provider_calls == ["body that needs a vector"]
    refreshed = await db_session.get(Memory, seeded.id)
    assert refreshed.embedding == [0.3] * 1536
    assert len(fake_vector_store.upserts) == 1
    assert fake_vector_store.upserts[0].id == str(seeded.id)


async def test_backfill_dry_run_writes_nothing(db_session, provider_calls, fake_vector_store):
    seeded = await _seed_vectorless(db_session)

    stats = await backfill_mod.backfill_memory_embeddings(db_session, dry_run=True)

    assert stats == {"scanned": 1, "updated": 0, "skipped": 0, "unpublished": 0}
    assert provider_calls == []
    refreshed = await db_session.get(Memory, seeded.id)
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

    assert stats == {"scanned": 0, "updated": 0, "skipped": 0, "unpublished": 0}
    assert provider_calls == ["has a vector"]


async def test_backfill_counts_provider_failures_as_skipped(db_session, monkeypatch):
    seeded = await _seed_vectorless(db_session)

    async def boom(self, text, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(LLMService, "generate_embedding", boom)

    stats = await backfill_mod.backfill_memory_embeddings(db_session)

    assert stats == {"scanned": 1, "updated": 0, "skipped": 1, "unpublished": 0}
    refreshed = await db_session.get(Memory, seeded.id)
    assert refreshed.embedding is None


async def test_backfill_skips_deleted_and_archived_rows(
    db_session, provider_calls, fake_vector_store
):
    # Deleted rows: text must not be re-sent to the provider, and the
    # republished vector would steal top_k slots from live rows in search.
    from datetime import UTC, datetime

    await _seed_vectorless(db_session, status="deleted", title="Deleted", deleted_at=datetime.now(UTC))
    await _seed_vectorless(db_session, status="archived", title="Archived")

    stats = await backfill_mod.backfill_memory_embeddings(db_session, dry_run=True)

    assert stats == {"scanned": 0, "updated": 0, "skipped": 0, "unpublished": 0}
    assert provider_calls == []


async def test_backfill_publish_failure_keeps_column_counts_unpublished(
    db_session, provider_calls, monkeypatch
):
    # Index outage during publish (e.g. PG store against SQLite, where it
    # cannot write): the column must be KEPT -- it is searchable via the
    # cosine fallback, and clearing it would strand the row vectorless.
    # The row counts as unpublished, never as a false success.
    seeded = await _seed_vectorless(db_session)

    async def failing_publish(db, memory):
        return False

    monkeypatch.setattr(
        "api.services.memory_service.publish_memory_vector", failing_publish
    )

    stats = await backfill_mod.backfill_memory_embeddings(db_session)

    assert stats == {"scanned": 1, "updated": 0, "skipped": 0, "unpublished": 1}
    refreshed = await db_session.get(Memory, seeded.id)
    assert refreshed.embedding == [0.3] * 1536


async def test_backfill_local_guard(db_session):
    assert backfill_mod._is_local_database("sqlite+aiosqlite:///./dev.db") is True
    assert backfill_mod._is_local_database("postgresql+asyncpg://u:p@localhost:5432/db") is True
    assert backfill_mod._is_local_database("postgresql+asyncpg://u:p@db.internal.example/db") is False
