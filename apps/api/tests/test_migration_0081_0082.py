"""Unit tests for Alembic migrations 0081 (RLS initplan + overlap cleanup) and 0082 (FK/dup indexes)."""

from __future__ import annotations

import importlib.util
import pathlib

from api.models.schema import LoopCheckpoint

VERSIONS_DIR = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _load(filename: str):
    spec = importlib.util.spec_from_file_location(filename[:-3], VERSIONS_DIR / filename)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


m0081 = _load("0081_rls_initplan_and_policy_cleanup.py")
m0082 = _load("0082_fk_and_duplicate_indexes.py")


def test_revision_chain_0080_to_0082():
    assert m0081.revision == "0081"
    assert m0081.down_revision == "0080"
    assert m0082.revision == "0082"
    assert m0082.down_revision == "0081"


def test_wrap_initplan_idempotent_and_reversible():
    samples = [
        "(workspace_id = (NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid)",
        "((user_id = auth.uid()) OR ((user_id)::text = NULLIF(current_setting('app.user_id'::text, true), ''::text)))",
        "(EXISTS (SELECT 1 FROM webhooks w WHERE ((w.id = webhook_deliveries.webhook_id) AND ((w.tenant_id)::text = NULLIF(current_setting('app.tenant_id'::text, true), ''::text)))))",
        "(((tenant_id)::text = NULLIF(current_setting('app.tenant_id'::text, true), ''::text)) AND ((user_id)::text = NULLIF(current_setting('app.user_id'::text, true), ''::text)))",
        "true",
    ]
    for s in samples:
        wrapped = m0081._wrap_initplan(s)
        assert m0081._wrap_initplan(wrapped) == wrapped, f"not idempotent: {wrapped}"
        assert m0081._unwrap_initplan(wrapped) == s, f"not reversible: {wrapped} -> {m0081._unwrap_initplan(wrapped)}"
        if "current_setting(" in s or "auth." in s:
            assert "(SELECT " in wrapped


def test_wrap_initplan_preserves_already_wrapped():
    already = "(workspace_id = (NULLIF((SELECT current_setting('app.workspace_id'::text, true)), ''::text))::uuid)"
    assert m0081._wrap_initplan(already) == already


def test_unwrap_initplan_handles_pg16_catalog_aliases():
    aliased_guc = (
        "(workspace_id = (NULLIF(( SELECT current_setting('app.workspace_id'::text, true) AS current_setting), ''::text))::uuid)"
    )
    assert m0081._unwrap_initplan(aliased_guc) == (
        "(workspace_id = (NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid)"
    )
    aliased_auth = "((user_id = ( SELECT auth.uid() AS uid)) OR ((user_id)::text = NULLIF(( SELECT current_setting('app.user_id'::text, true) AS current_setting), ''::text)))"
    assert m0081._unwrap_initplan(aliased_auth) == (
        "((user_id = auth.uid()) OR ((user_id)::text = NULLIF(current_setting('app.user_id'::text, true), ''::text)))"
    )


def test_0081_invite_role_guard_preserves_0072_scope():
    class _FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

    class _FakeBind:
        def __init__(self, roles):
            self._roles = roles

        def execute(self, _stmt, _params=None):
            return _FakeResult([(r,) for r in self._roles])

    guard = m0081._invite_role_guard(_FakeBind(["postgres", "vaeloom_app"]))
    assert "pg_has_role(current_user, 'postgres', 'member')" in guard
    assert "pg_has_role(current_user, 'vaeloom_app', 'member')" in guard
    assert "service_role" not in guard
    assert m0081._invite_role_guard(_FakeBind([])) == "false"


def test_0082_fk_indexes_complete_and_unique():
    assert len(m0082.FK_INDEXES) == 19
    names = [name for name, _t, _c in m0082.FK_INDEXES]
    pairs = [(t, c) for _name, t, c in m0082.FK_INDEXES]
    assert len(set(names)) == 19
    assert len(set(pairs)) == 19
    assert "idx_webhook_deliveries_webhook_id" in m0082.HISTORICAL_INDEXES


def test_0082_head_contains_rls_coverage_sentinel():
    import ast

    src = (VERSIONS_DIR / "0082_fk_and_duplicate_indexes.py").read_text(encoding="utf-8")
    assert "incomplete RLS coverage" in src
    tree = ast.parse(src)
    upgrade_fn = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "upgrade"
    )
    calls = {
        node.func.id
        for node in ast.walk(upgrade_fn)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "_assert_chain_coverage" in calls, "upgrade() must invoke _assert_chain_coverage(bind)"


def test_loop_checkpoint_has_no_duplicate_workspace_index():
    col = LoopCheckpoint.__table__.c.workspace_id
    assert not col.index, "LoopCheckpoint.workspace_id must not set index=True alongside explicit Index"
    idx_names = {idx.name for idx in LoopCheckpoint.__table__.indexes}
    assert "idx_loop_checkpoints_workspace_id" in idx_names
    assert "ix_loop_checkpoints_workspace_id" not in idx_names
