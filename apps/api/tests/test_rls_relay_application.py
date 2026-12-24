"""Tests for the A5 application half: the relay opt-in and the dual-write.

The database half of A5 lives in migrations 0075--0078 and is proved against
a real PostgreSQL in ``test_rls_scoped_app_role_live_pg.py``. These tests
cover the two application-side obligations that no migration can discharge:

* the background relay sets the ``app.background_relay`` opt-in, and only the
  relay does;
* an outbox row is written with the tenant that owns the event, because a
  row without one is invisible under the scoped policy 0077 installed.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import pytest


class _FakeDialect:
    name = "postgresql"


class _FakeBind:
    dialect = _FakeDialect()


class _FakeSession:
    """Records the statements a session was asked to run."""

    def __init__(self, dialect: str = "postgresql"):
        self.bind = _FakeBind()
        if dialect != "postgresql":
            self.bind = type("_OtherBind", (), {"dialect": type("_D", (), {"name": dialect})})()
        self.statements: list[tuple[str, object]] = []
        self.added: list[object] = []
        self.committed = False
        self.rolled_back = False

    def add(self, obj):
        self.added.append(obj)
        return None

    async def execute(self, statement, parameters=None):
        self.statements.append((str(statement), parameters))
        return None

    async def commit(self):
        self.committed = True

    async def rollback(self):
        self.rolled_back = True

    async def close(self):
        return None


def _patch_factory(monkeypatch, session: _FakeSession):
    import api.database as database

    @asynccontextmanager
    async def factory():
        yield session

    monkeypatch.setattr(database, "async_session_factory", factory)


async def test_the_relay_session_sets_the_opt_in(monkeypatch):
    from api.database import background_relay_session

    session = _FakeSession()
    _patch_factory(monkeypatch, session)

    async with background_relay_session():
        pass

    joined = " ".join(statement for statement, _ in session.statements)
    assert "set_config('app.background_relay', 'on', true)" in joined, (
        "the relay session did not set the opt-in the outbox policy reads"
    )


async def test_the_relay_opt_in_is_transaction_scoped(monkeypatch):
    """``SET LOCAL``, not ``SET``.

    A session-scoped custom GUC survives on a pooled connection, and the next
    request that borrows that connection would inherit the relay's
    cross-tenant reach. That is the same class of bug as a session-scoped
    ``app.tenant_id``, which is why ``scoped_session`` uses ``is_local=true``
    and the relay must too.
    """
    from api.database import background_relay_session

    session = _FakeSession()
    _patch_factory(monkeypatch, session)

    async with background_relay_session():
        pass

    statements = [statement for statement, _ in session.statements]
    setting = [s for s in statements if "app.background_relay" in s]
    assert setting, "no background_relay statement was issued"
    assert setting[0].rstrip().endswith(", true)"), (
        f"the opt-in is not transaction-scoped: {setting[0]}"
    )


async def test_the_relay_session_commits_and_rolls_back(monkeypatch):
    from api.database import background_relay_session

    committed = _FakeSession()
    _patch_factory(monkeypatch, committed)
    async with background_relay_session():
        pass
    assert committed.committed

    failed = _FakeSession()
    _patch_factory(monkeypatch, failed)
    with pytest.raises(RuntimeError):
        async with background_relay_session():
            raise RuntimeError("boom")
    assert failed.rolled_back


async def test_the_relay_session_is_a_no_op_on_sqlite(monkeypatch):
    """SQLite has no GUCs and no RLS; the statement would only fail there."""
    from api.database import background_relay_session

    session = _FakeSession(dialect="sqlite")
    _patch_factory(monkeypatch, session)

    async with background_relay_session():
        pass

    joined = " ".join(statement for statement, _ in session.statements)
    assert "background_relay" not in joined


def test_the_outbox_row_falls_back_to_the_request_tenant(monkeypatch):
    """A caller that forgets the tenant must not write a scopeless row."""
    from api.middleware.tenant import TenantContext
    from api.services.outbox import record_outbox_event

    tenant = uuid.uuid4()
    TenantContext.set(
        tenant_id=str(tenant), workspace_id=str(uuid.uuid4()), user_id=str(uuid.uuid4())
    )
    try:
        session = _FakeSession()
        event = record_outbox_event(
            session, event_type="event.proof", payload={"k": "v"}
        )
        assert event.tenant_id == tenant, (
            "the outbox row has no tenant; under the scoped policy 0077 "
            "installed it would be invisible to the app role"
        )
    finally:
        TenantContext.clear()


def test_an_explicit_tenant_wins_over_the_context():
    from api.services.outbox import record_outbox_event

    explicit = uuid.uuid4()
    event = record_outbox_event(
        _FakeSession(),
        event_type="event.proof",
        payload={"k": "v"},
        tenant_id=explicit,
    )
    assert event.tenant_id == explicit
