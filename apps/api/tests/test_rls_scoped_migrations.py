"""Unit proof for the A5 staged-RLS migrations (0075--0078).

The live proof lives in ``tests/test_rls_scoped_app_role_live_pg.py`` and runs
against a real PostgreSQL. This file is the fast half: it pins the *shape* of
the SQL the migrations generate and the agreement between the four stages,
without needing a database. It exists because the live suite only runs in the
PostgreSQL workflow, and a drift between two stages would otherwise be
discovered only there -- after the chain had already been applied somewhere.

What is pinned
--------------
* the revision chain is linear and lands on the current head;
* the four stages agree on which tables are scoped and which are relay-
  operated. A table added to one list and not the other would be classified
  in 0075 and never enforced in 0077, or enforced without being classified;
* the scoped predicate keys on the tenant and is never the literal ``true``;
* the outbox predicate carries the relay branch, so the relay keeps working;
* the downgrade restores the policy shape that was measured, not a safer
  shape it never had;
* the backfill batches, and selects the column it joins on -- the bug that
  made the first live run fail with "column b.workspace_id does not exist";
* no statement binds a list parameter. The asyncpg driver will not infer an
  array type for a ``text()`` bind, and the failure arrives at execution
  time with a type error that has nothing to do with the migration's intent.
"""

from __future__ import annotations

import importlib.util
import pathlib

import pytest

VERSIONS = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _load(filename: str):
    path = VERSIONS / filename
    assert path.exists(), f"migration not found at {path}"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


classify = _load("0075_rls_classify.py")
backfill = _load("0076_rls_backfill.py")
enforce = _load("0077_rls_enforce.py")
assert_ = _load("0078_rls_assert.py")


def test_the_four_stages_form_a_linear_chain():
    assert classify.revision == "0075"
    assert classify.down_revision == "0074"
    assert backfill.revision == "0076"
    assert backfill.down_revision == "0075"
    assert enforce.revision == "0077"
    assert enforce.down_revision == "0076"
    assert assert_.revision == "0078"
    assert assert_.down_revision == "0077"


def test_the_stages_agree_on_which_tables_are_scoped():
    """A table in one list and not the other is a silent hole.

    0075 classifies, 0076 backfills, 0077 enforces and 0078 asserts. The
    lists have to be the same set, or a table gets classified and never
    scoped -- which is exactly the defect A5 exists to remove.
    """
    assert set(classify.SCOPED_TABLES) == set(enforce.SCOPED_TABLES)
    assert set(classify.RELAY_TABLES) == set(enforce.RELAY_TABLES)
    assert set(classify.SCOPED_TABLES) == set(assert_.SCOPED_TABLES)
    assert set(classify.RELAY_TABLES) == set(assert_.RELAY_TABLES)
    assert set(backfill.BACKFILL_TABLES) == (
        set(enforce.SCOPED_TABLES) | set(enforce.RELAY_TABLES)
    )


def test_the_marketplace_is_public_by_design_and_not_scoped():
    assert "marketplace_listings" in classify.PUBLIC_BY_DESIGN
    assert "marketplace_reviews" in classify.PUBLIC_BY_DESIGN
    scoped = set(classify.SCOPED_TABLES) | set(classify.RELAY_TABLES)
    assert not scoped & set(classify.PUBLIC_BY_DESIGN)


def test_the_scoped_predicate_keys_on_the_tenant_and_is_never_true():
    predicate = enforce._app_scope_predicate("tool_registry")
    assert "app.tenant_id" in predicate
    # ``current_setting('app.tenant_id', true)`` carries a ``true`` of its own
    # -- that is the missing-ok flag, not a predicate. What must not be there
    # is the whole expression being ``true``.
    assert predicate.strip() != "true"
    assert not predicate.strip().lower().startswith("(true")
    assert "using (true)" not in predicate.lower()


def test_the_outbox_predicate_carries_the_relay_branch():
    """Without the relay branch the outbox stalls instead of being isolated."""
    predicate = enforce._app_scope_predicate("outbox_events")
    assert "app.tenant_id" in predicate
    assert "app.background_relay" in predicate


def test_only_the_outbox_carries_the_relay_branch():
    """A registry table with the relay branch would be a cross-tenant read."""
    for table in enforce.SCOPED_TABLES:
        assert "background_relay" not in enforce._app_scope_predicate(table)


def test_the_downgrade_restores_the_measured_policy_shape():
    """The downgrade restores the unconditional grant, vaeloom_app included.

    A downgrade that restores a *safer* policy than the one that was measured
    is not a downgrade -- it is an unannounced behaviour change on the way
    down, and it would make the rollback proof disagree with reality.
    """
    source = pathlib.Path(enforce.__file__).read_text(encoding="utf-8")
    assert "TO postgres, service_role, vaeloom_app" in source
    assert "restore unconditional service policy" in source


def test_the_downgrade_restores_the_legacy_workspace_policy_verbatim():
    """The policy that 0077 removed is restored exactly as it was written."""
    assert "workspace_id IS NULL" in enforce._LEGACY_WORKSPACE_PREDICATE
    assert "app.workspace_id" in enforce._LEGACY_WORKSPACE_PREDICATE


def test_the_backfill_batches_and_selects_the_column_it_joins_on():
    """The first live run failed here: the batch CTE selected only ``id``.

    The join then referenced ``b.workspace_id``, which the CTE did not
    project, and PostgreSQL refused the statement. The failure was loud,
    which is why it was caught -- but a backfill that names a column it does
    not select is a bug that should not need a live database to find.
    """
    sql = backfill._backfill_sql("tool_registry")
    assert "SELECT id, workspace_id" in sql
    assert f"LIMIT {backfill.BATCH_SIZE}" in sql
    assert "EXIT WHEN changed = 0" in sql


def test_the_backfill_only_selects_rows_it_can_attribute():
    """A row whose lineage resolves to a NULL tenant must never be selected.

    Otherwise the loop would rewrite the same rows forever: the candidate set
    would not shrink, and the migration would not terminate.
    """
    sql = backfill._backfill_sql("tool_registry")
    assert "WHERE u.tenant_id IS NOT NULL" in sql
    assert "WHERE tenant_id IS NULL AND workspace_id IS NOT NULL" in sql


def test_no_statement_binds_a_list_parameter():
    """The asyncpg driver will not infer an array type for a ``text()`` bind.

    Docstrings are excluded: the migrations explain the hazard in prose, and
    a prose mention of ``ANY(:list)`` is not a statement that binds one.
    """
    import ast

    for module in (classify, backfill, enforce, assert_):
        source = pathlib.Path(module.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        docstrings: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                body = getattr(node, "body", [])
                if (
                    body
                    and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)
                ):
                    docstrings.add(body[0].value.value)
        offenders = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value not in docstrings
            and "ANY(:" in node.value
        ]
        assert not offenders, (
            f"{module.__name__} binds a list; asyncpg raises a type error at "
            f"execution time for that: {offenders[:1]}"
        )


def test_the_assertion_covers_exactly_the_tables_it_scopes():
    """An assertion that checks fewer tables than were scoped proves less.

    The check is behavioural rather than textual: the assertion is run
    against a fake catalog in which one table has lost its policy, and it
    has to notice.
    """

    class _Result:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    class _Bind:
        def __init__(self, missing: set[str]):
            self.missing = missing
            self.seen: list[str] = []

        def execute(self, statement, params=None):
            table = (params or {}).get("table")
            self.seen.append(table)
            if table in self.missing:
                return _Result(None)
            return _Result(("tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid",))

    bind = _Bind(missing=set())
    assert_._assert_scoped_tables_scoped(bind)
    assert set(bind.seen) == set(assert_.SCOPED_TABLES) | set(assert_.RELAY_TABLES), (
        "the assertion did not look at every table it is supposed to guard"
    )

    broken = _Bind(missing={"tool_registry"})
    with pytest.raises(RuntimeError, match="not scoped"):
        assert_._assert_scoped_tables_scoped(broken)


def test_the_assertion_rejects_an_unconditional_app_grant():
    """The assertion must be able to fail.

    A migration whose assertion cannot fail is a comment. This checks the
    negative control: the query it runs has to be capable of finding an
    offending policy, and it has to look at the app role and the literal
    ``true`` rather than at something that cannot occur.
    """
    source = pathlib.Path(assert_.__file__).read_text(encoding="utf-8")
    assert "'vaeloom_app' = ANY(p.roles)" in source
    assert "lower(btrim(p.qual)) = 'true'" in source
    assert "raise RuntimeError" in source


def test_the_scopeless_tables_keep_their_recorded_call_sites():
    """The accepted-risk decision is only reviewable if it names the code."""
    for table in classify.SCOPELESS:
        assert table in classify.SCOPELESS_CALL_SITES, (
            f"{table} is scopeless but no live call site is recorded"
        )
        assert classify.SCOPELESS_CALL_SITES[table]
