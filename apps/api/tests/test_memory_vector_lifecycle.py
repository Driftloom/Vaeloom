"""Vector lifecycle for memory rows: publish, refresh, unpublish.

Pins the two remediation guarantees:

* ``publish_memory_vector`` refuses the ephemeral ``FallbackVectorStore`` so a
  "successful" write cannot vanish before the next search, while ordinary
  vector-store implementations (and test doubles) still work.
* Profile writers publish newly generated vectors to the primary index, and
  writers that mutate an existing row refresh or clear/unpublish its vector so
  the index and the cosine fallback never rank outdated text.
"""

import uuid

import pytest
from sqlalchemy import select

from api.models.schema import Memory, User, Workspace
from api.services import profile_service as profile_service_module
from api.services.llm_service import LLMService
from api.services.memory_service import (
    build_memory,
    publish_memory_vector,
    refresh_memory_vector,
)

pytestmark = pytest.mark.asyncio


class _RecordingVectorStore:
    def __init__(self):
        self.records: dict[str, object] = {}
        self.upserts: list = []
        self.deletes: list[str] = []
        self.fail_upsert = False

    async def upsert(self, embeddings, session=None):
        if self.fail_upsert:
            raise RuntimeError("vector index unavailable")
        for rec in embeddings:
            self.records[rec.id] = rec
            self.upserts.append(rec)

    async def delete(self, ids, session=None):
        for id_ in ids:
            self.deletes.append(id_)
            self.records.pop(id_, None)


def _ids():
    return {
        "user_id": str(uuid.uuid4()),
        "workspace_id": str(uuid.uuid4()),
        "tenant_id": str(uuid.uuid4()),
        "id": uuid.uuid4(),
    }


async def _seed_workspace(db_session):
    tenant_id = uuid.uuid4()
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    db_session.add(
        Workspace(id=workspace_id, name="Vector WS", user_id=user_id)
    )
    db_session.add(
        User(
            id=user_id,
            email=f"vector-{user_id}@vaeloom.test",
            password_hash="x",
            display_name="Vector Tester",
            tenant_id=tenant_id,
        )
    )
    await db_session.flush()
    return user_id, workspace_id


async def test_publish_rejects_ephemeral_fallback_store(db_session, monkeypatch):
    from api.infrastructure.vector_store import FallbackVectorStore

    store = FallbackVectorStore()
    monkeypatch.setattr(
        "api.infrastructure.vector_store.get_vector_store", lambda: store
    )
    memory = await build_memory(
        db_session,
        memory_type="project",
        domain="test",
        status="active",
        title="Fallback target",
        content="body",
        embedding=None,
        **_ids(),
    )
    memory.embedding = [0.1] * 1536

    assert await publish_memory_vector(db_session, memory) is False
    assert store._records == {}, "ephemeral fallback must not accept a publish"


async def test_publish_accepts_non_fallback_store(db_session, monkeypatch):
    store = _RecordingVectorStore()
    monkeypatch.setattr(
        "api.infrastructure.vector_store.get_vector_store", lambda: store
    )
    memory = await build_memory(
        db_session,
        memory_type="project",
        domain="test",
        status="active",
        title="Indexed target",
        content="body",
        embedding=None,
        **_ids(),
    )
    memory.embedding = [0.25] * 1536

    assert await publish_memory_vector(db_session, memory) is True
    assert store.records[str(memory.id)].vector == [0.25] * 1536


async def test_profile_creation_publishes_generated_vector_to_primary_index(
    db_session, monkeypatch
):
    store = _RecordingVectorStore()
    monkeypatch.setattr(
        "api.infrastructure.vector_store.get_vector_store", lambda: store
    )
    user_id, workspace_id = await _seed_workspace(db_session)

    await profile_service_module.profile_service.add_skill(
        str(user_id), str(workspace_id), "Python", 0.95, db=db_session
    )
    await db_session.flush()

    rows = (
        await db_session.execute(select(Memory).where(Memory.workspace_id == workspace_id))
    ).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.embedding is not None
    assert str(row.id) in store.records, "profile creation never reached the primary index"
    record = store.records[str(row.id)]
    assert record.vector == [0.1] * 1536
    assert record.metadata["source_type"] == "memory"


async def test_profile_update_refreshes_primary_index_vector(db_session, monkeypatch):
    calls: list[str] = []

    async def fake_embedding(self, text, *args, **kwargs):
        calls.append(text)
        return [0.5] * 1536 if "Rust" in text else [0.2] * 1536

    monkeypatch.setattr(LLMService, "generate_embedding", fake_embedding)
    store = _RecordingVectorStore()
    monkeypatch.setattr(
        "api.infrastructure.vector_store.get_vector_store", lambda: store
    )
    user_id, workspace_id = await _seed_workspace(db_session)

    await profile_service_module.profile_service.add_skill(
        str(user_id), str(workspace_id), "Python", 0.95, db=db_session
    )
    await db_session.flush()
    row = (
        await db_session.execute(
            select(Memory).where(
                Memory.workspace_id == workspace_id, Memory.type == "profile"
            )
        )
    ).scalars().one()
    assert store.records[str(row.id)].vector == [0.2] * 1536
    row_id = str(row.id)

    await profile_service_module.profile_service.add_skill(
        str(user_id), str(workspace_id), "Rust", 0.95, db=db_session
    )
    await db_session.flush()

    refreshed = await db_session.get(Memory, row.id)
    assert "Rust" in calls[-1], "new content was never sent to the embedding provider"
    assert refreshed.embedding is not None
    assert store.records[row_id].vector == [0.5] * 1536
    assert store.deletes == []


async def test_profile_update_embedding_failure_clears_vector_and_unpublishes(
    db_session, monkeypatch
):
    async def initial_embedding(self, text, *args, **kwargs):
        return [0.2] * 1536

    monkeypatch.setattr(LLMService, "generate_embedding", initial_embedding)
    store = _RecordingVectorStore()
    monkeypatch.setattr(
        "api.infrastructure.vector_store.get_vector_store", lambda: store
    )
    user_id, workspace_id = await _seed_workspace(db_session)

    await profile_service_module.profile_service.add_skill(
        str(user_id), str(workspace_id), "Python", 0.95, db=db_session
    )
    await db_session.flush()
    row = (
        await db_session.execute(
            select(Memory).where(
                Memory.workspace_id == workspace_id, Memory.type == "profile"
            )
        )
    ).scalars().one()
    row_id = str(row.id)
    assert row_id in store.records

    async def boom(self, text, *args, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(LLMService, "generate_embedding", boom)
    await profile_service_module.profile_service.add_skill(
        str(user_id), str(workspace_id), "Rust", 0.95, db=db_session
    )
    await db_session.flush()

    refreshed = await db_session.get(Memory, row.id)
    assert refreshed.embedding is None
    assert row_id not in store.records, "stale vector remained in the primary index"
    assert store.deletes == [row_id]


async def test_profile_update_publish_failure_clears_vector_and_unpublishes(
    db_session, monkeypatch
):
    store = _RecordingVectorStore()
    monkeypatch.setattr(
        "api.infrastructure.vector_store.get_vector_store", lambda: store
    )
    user_id, workspace_id = await _seed_workspace(db_session)

    await profile_service_module.profile_service.add_skill(
        str(user_id), str(workspace_id), "Python", 0.95, db=db_session
    )
    await db_session.flush()
    row = (
        await db_session.execute(
            select(Memory).where(
                Memory.workspace_id == workspace_id, Memory.type == "profile"
            )
        )
    ).scalars().one()
    row_id = str(row.id)
    assert row_id in store.records

    store.fail_upsert = True
    await profile_service_module.profile_service.add_skill(
        str(user_id), str(workspace_id), "Rust", 0.95, db=db_session
    )
    await db_session.flush()

    refreshed = await db_session.get(Memory, row.id)
    assert refreshed.embedding is None
    assert row_id not in store.records
    assert store.deletes == [row_id]


async def test_refresh_uses_updated_text_for_embedding(db_session, monkeypatch):
    calls: list[str] = []

    async def fake_embedding(self, text, *args, **kwargs):
        calls.append(text)
        return [0.3] * 1536

    monkeypatch.setattr(LLMService, "generate_embedding", fake_embedding)
    store = _RecordingVectorStore()
    monkeypatch.setattr(
        "api.infrastructure.vector_store.get_vector_store", lambda: store
    )
    memory = await build_memory(
        db_session,
        memory_type="project",
        domain="test",
        status="active",
        title="Old title",
        content="old body",
        content_hash="pinned-hash",
        embedding=None,
        **_ids(),
    )
    db_session.add(memory)
    await db_session.flush()

    memory.content = "new body"
    memory.embedding = None
    assert await refresh_memory_vector(db_session, memory) is True
    assert calls == ["new body"]
    assert memory.embedding is not None
    assert store.records[str(memory.id)].vector == [0.3] * 1536
