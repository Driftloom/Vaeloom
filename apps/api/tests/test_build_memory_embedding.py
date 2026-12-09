"""``build_memory`` embedding guarantee -- every writer, one behaviour.

Before this suite, ``build_memory`` validated type/status/provenance but
never embedded: 22 of 25 production call sites stored rows with no vector,
so profile imports were invisible to vector search (the cosine fallback
only runs when the primary vector store returns nothing). The fix lives in
the builder itself -- snapshotted here with positive and negative controls:

* no ``embedding=`` supplied -> the builder embeds (mock provider [0.1]*1536)
* explicit ``embedding=`` (even ``None``) -> respected, provider not called
* provider failure -> ``None`` plus a warning, never an exception into the
  caller's transaction (mirrors ``create_memory``'s broad-except contract)
* illegal type -> refused before any provider call (validate-first)
* ``eeo_vault`` rows embed title+summary only -- never the demographics
  JSON in ``content``
"""

import uuid

import pytest

from api.services.llm_service import LLMService
from api.services.memory_service import build_memory
from api.services.memory_type_packs import MemoryTypeRejected


@pytest.fixture
def provider_calls(monkeypatch):
    calls: list[str] = []

    async def fake(self, text, **kwargs):
        calls.append(text)
        return [0.2] * 1536

    monkeypatch.setattr(LLMService, "generate_embedding", fake)
    return calls


def _ids():
    return {
        "user_id": str(uuid.uuid4()),
        "workspace_id": str(uuid.uuid4()),
        "tenant_id": str(uuid.uuid4()),
        "id": uuid.uuid4(),
    }


async def test_builder_embeds_when_caller_supplies_no_embedding(db_session, provider_calls):
    memory = await build_memory(
        db_session,
        memory_type="project",
        domain="test",
        status="active",
        title="Search ranker",
        content="Built a hybrid search ranker",
        **_ids(),
    )
    assert memory.embedding == [0.2] * 1536
    assert provider_calls == ["Built a hybrid search ranker"]


async def test_builder_respects_explicit_embedding_none(db_session, provider_calls):
    memory = await build_memory(
        db_session,
        memory_type="project",
        domain="test",
        status="active",
        title="No vector by choice",
        content="body",
        embedding=None,
        **_ids(),
    )
    assert memory.embedding is None
    assert provider_calls == []


async def test_builder_survives_provider_failure(db_session, monkeypatch):
    async def boom(self, text, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(LLMService, "generate_embedding", boom)
    memory = await build_memory(
        db_session,
        memory_type="project",
        domain="test",
        status="active",
        title="Degraded",
        content="body",
        **_ids(),
    )
    assert memory.embedding is None


async def test_builder_refuses_illegal_type_before_any_provider_call(
    db_session, provider_calls
):
    with pytest.raises(MemoryTypeRejected):
        await build_memory(
            db_session,
            memory_type="definitely_not_a_pack_type",
            domain="test",
            status="active",
            title="never embedded",
            content="body",
            **_ids(),
        )
    assert provider_calls == []


async def test_eeo_vault_embeds_title_never_demographics_content(
    db_session, provider_calls
):
    demographics = '{"gender": "f", "ethnicity": "x", "veteran": true}'
    memory = await build_memory(
        db_session,
        memory_type="eeo_vault",
        domain="test",
        status="active",
        title="EEO vault",
        summary="self-id vault",
        content=demographics,
        **_ids(),
    )
    assert memory.embedding == [0.2] * 1536
    assert provider_calls == ["EEO vault"]
    assert demographics not in provider_calls
