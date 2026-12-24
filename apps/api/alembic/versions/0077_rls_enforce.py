"""Replace the unconditional app-role grants with tenant-scoped policies (A5.3).

Revision ID: 0077
Revises: 0076
Create Date: 2026-12-05

Why this exists
---------------
Measured against a real PostgreSQL 16 database at head 0074, six tenant-bearing
tables granted ``vaeloom_app`` an unconditional ``USING (true)`` predicate:

    evaluation_records, model_registry, policy_registry,
    prompt_versions, tool_registry, outbox_events

Five of them already carried a narrower policy -- ``p_<table>_tenant_isolation``
-- but that policy was granted ``TO authenticated``, a role the application
does not connect as. The application connects as ``vaeloom_app``. For the
application role, therefore, the narrow policy did not exist and the
unconditional grant was the entire isolation boundary. It was not a boundary.

The five registry tables are read and written by ``routers/registries.py``
without a tenant filter of their own: ``list_tools``, ``get_tool``,
``list_models``, ``list_policies``, ``list_prompts`` and ``list_evaluations``
all select straight from the table and rely on RLS to scope them. A
conditional filter in the query would have been the fix for one endpoint;
RLS is the fix for the table, including the paths nobody remembered to audit.

What this revision changes
--------------------------
For each of the five registry tables:

1. ``p_<table>_service`` is recreated for ``service_role, postgres`` only.
   The service path keeps its unconditional access -- it is the role that
   administers the database, and an unconditional grant there is what the
   name says it is.
2. ``p_<table>_tenant_isolation`` is dropped. It is not merely redundant: it
   grants ``workspace_id IS NULL OR workspace_id = <current workspace>``, and
   permissive policies combine with OR. Keeping it would have *widened*
   access -- every tenant-wide row of every tenant has a NULL
   ``workspace_id``, so the branch that matches NULL is a cross-tenant read.
3. ``p_<table>_app_scope`` is created for ``vaeloom_app, authenticated`` with
   the same shape the already-correct ``p_events_tenant`` uses:

       tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid

   The predicate is the tenant, not the workspace: a tenant-wide registry
   entry (``workspace_id IS NULL``, ``tenant_id`` set) is legitimate and must
   be visible to every workspace in that tenant and to no other tenant.

For ``outbox_events`` the same shape applies, plus one branch:

    tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
    OR current_setting('app.background_relay', true) = 'on'

``outbox_events`` is the transactional outbox. Its consumer is the
background relay, which claims due events across every tenant -- a
tenant-scoped policy with no relay branch would silently stall the outbox
instead of isolating it, and a stalled outbox is a lost event. The relay
branch is an explicit opt-in that the relay path sets for its own session
(``database.background_relay_session``); no request path sets it, so it is
not a way for a tenant to widen its own reach.

What this revision deliberately does NOT change
----------------------------------------------
The scopeless tables keep their unconditional app-role grant. The call-site
audit recorded in 0075 found live application call sites for every one of
them -- ``agent_schedules`` (daemon poller), ``event_subscriptions``
(``services/event_service.py``), ``memory_taxonomy_ledger``
(``services/memory_service.py``) and the rest. Stripping ``vaeloom_app``
from those tables would be the 0054 outage again, under a different name.
They stay as they are, listed as accepted risk in
``public.rls_scope_classification``, and they are out of scope for the 0078
assertion, which covers tenant-bearing tables.

The marketplace tables also stay as they are: ``marketplace_listings`` and
``marketplace_reviews`` are a public catalogue by design, with an explicit
``marketplace_reviews_public_read`` policy granted to ``PUBLIC``.

Downgrade restores the previous policies exactly. It is data-preserving: no
row is touched by this revision, only policies are.
"""

from __future__ import annotations

import importlib.util
import pathlib
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0077"
down_revision: Union[str, None] = "0076"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MIGRATION_ID = "0077"

#: The tenant-scoped registry tables.
SCOPED_TABLES = (
    "evaluation_records",
    "model_registry",
    "policy_registry",
    "prompt_versions",
    "tool_registry",
)

#: Tables whose app-role access is deliberately cross-tenant.
RELAY_TABLES = ("outbox_events",)

#: The tenant predicate. Identical in shape to ``p_events_tenant``, which was
#: already correct.
_TENANT_PREDICATE = (
    "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
)

#: The relay branch. Only the background relay sets this GUC.
_RELAY_BRANCH = "current_setting('app.background_relay', true) = 'on'"

#: The workspace-based predicate that 0053 wrote and this revision removes.
#: Kept verbatim so the downgrade restores the policy exactly as it was.
_LEGACY_WORKSPACE_PREDICATE = (
    "((workspace_id IS NULL) OR (workspace_id = "
    "(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid))"
)


def _load_strict_exec():
    path = pathlib.Path(__file__).resolve().parent.parent / "_strict_exec.py"
    spec = importlib.util.spec_from_file_location("alembic_strict_exec", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.strict_exec


strict_exec = _load_strict_exec()


def _app_scope_predicate(table: str) -> str:
    if table in RELAY_TABLES:
        return f"({_TENANT_PREDICATE} OR {_RELAY_BRANCH})"
    return f"({_TENANT_PREDICATE})"


def _drop_policy(bind, table: str, policy: str) -> None:
    strict_exec(
        MIGRATION_ID,
        bind,
        f"DROP POLICY IF EXISTS {policy} ON public.{table};",
        context=f"drop policy {policy} on {table}",
    )


def _create_service_policy(bind, table: str) -> None:
    """The service role keeps unconditional access; the app role does not."""
    _drop_policy(bind, table, f"p_{table}_service")
    strict_exec(
        MIGRATION_ID,
        bind,
        f"""
        CREATE POLICY p_{table}_service ON public.{table} FOR ALL
        TO service_role, postgres
        USING (true) WITH CHECK (true);
        """,
        context=f"service-only policy on {table}",
    )


def _create_app_scope_policy(bind, table: str) -> None:
    predicate = _app_scope_predicate(table)
    strict_exec(
        MIGRATION_ID,
        bind,
        f"""
        CREATE POLICY p_{table}_app_scope ON public.{table} FOR ALL
        TO vaeloom_app, authenticated
        USING ({predicate}) WITH CHECK ({predicate});
        """,
        context=f"tenant-scoped app policy on {table}",
    )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in SCOPED_TABLES:
        _create_service_policy(bind, table)
        # The workspace-based policy has to go, not just be superseded:
        # permissive policies are OR-ed, so a policy whose predicate admits
        # every NULL-workspace row of every tenant would keep the
        # cross-tenant read open.
        _drop_policy(bind, table, f"p_{table}_tenant_isolation")
        _create_app_scope_policy(bind, table)

    for table in RELAY_TABLES:
        _create_service_policy(bind, table)
        _create_app_scope_policy(bind, table)

    strict_exec(
        MIGRATION_ID,
        bind,
        """
        COMMENT ON POLICY p_outbox_events_app_scope ON public.outbox_events IS
        'A5.3 tenant-scoped outbox access. The background_relay branch is set '
        'by database.background_relay_session for the cross-tenant relay '
        'tick; no request path sets it.';
        """,
        context="outbox relay policy comment",
    )

    print(
        "[0077] scoped app policies applied to "
        f"{list(SCOPED_TABLES) + list(RELAY_TABLES)}"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in SCOPED_TABLES + RELAY_TABLES:
        _drop_policy(bind, table, f"p_{table}_app_scope")
        # Restore the unconditional grant the way it was, including the
        # ``vaeloom_app`` role. The downgrade puts the database back into the
        # state that was measured, not into a safer state it never had.
        _drop_policy(bind, table, f"p_{table}_service")
        strict_exec(
            MIGRATION_ID,
            bind,
            f"""
            CREATE POLICY p_{table}_service ON public.{table} FOR ALL
            TO postgres, service_role, vaeloom_app
            USING (true) WITH CHECK (true);
            """,
            context=f"restore unconditional service policy on {table}",
        )

    for table in SCOPED_TABLES:
        strict_exec(
            MIGRATION_ID,
            bind,
            f"""
            CREATE POLICY p_{table}_tenant_isolation ON public.{table} FOR ALL
            TO authenticated
            USING ({_LEGACY_WORKSPACE_PREDICATE})
            WITH CHECK ({_LEGACY_WORKSPACE_PREDICATE});
            """,
            context=f"restore legacy workspace policy on {table}",
        )

    print("[0077] restored the pre-0077 policies")
