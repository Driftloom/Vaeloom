"""Optimize RLS initplans and eliminate overlapping permissive policies (0081).

Revision ID: 0081
Revises: 0080
Create Date: 2026-12-29

Why this exists
---------------
Supabase Performance Advisor flagged two policy-level issues on ``public``:

1. ``0003_auth_rls_initplan``: 99 policies call ``current_setting(...)`` or
   ``auth.<fn>(...)`` directly inside ``USING`` / ``WITH CHECK`` clauses,
   causing PostgreSQL to re-evaluate them per row instead of once per query
   via an ``InitPlan``. Wrapping each bare call in ``(SELECT ...)`` fixes the
   planner behavior without altering RLS semantics.
2. ``0006_multiple_permissive_policies``: four tables carried overlapping
   permissive policies for the same role and action:
   - ``public.marketplace_reviews`` (``p_marketplace_reviews_user`` FOR ALL
     overlapped ``p_marketplace_reviews_select`` on SELECT).
   - ``public.webhook_deliveries`` (``p_webhook_deliveries_service`` granted
     ``FOR ALL USING (true)`` to ``vaeloom_app`` alongside
     ``p_webhook_deliveries_tenant`` -- a real tenant-isolation bypass, not
     just a performance warning).
   - ``public.workspace_users`` (``p_workspace_users_accept_invite`` and
     ``p_workspace_users_write`` both permitted INSERT for ``vaeloom_app``).
   - ``public.workspaces`` (``p_workspaces_write`` FOR ALL shadowed SELECT
     alongside ``p_workspaces_select`` and ``p_workspaces_accept_invite``).

What this revision does
-----------------------
1. Consolidates the four overlapping policy groups while keeping every
   existing tenant/workspace/user fail-closed boundary intact (and tightening
   ``p_webhook_deliveries_service`` so ``vaeloom_app`` is scoped solely by
   ``p_webhook_deliveries_tenant``).
2. Rewrites every remaining bare ``current_setting(...)`` and ``auth.<fn>(...)``
   call across ``public`` policies to ``(SELECT ...)`` via ``ALTER POLICY``
   (idempotent; preserves roles, command, and parenthesised boolean grouping).
3. Asserts the resulting RLS posture (coverage, no unconditional
   ``vaeloom_app`` grant on tenant-bearing tables or ``webhook_deliveries``,
   and zero remaining unwrapped calls).

Downgrade restores the pre-0081 policies verbatim for reversibility proofs
(note: ``downgrade`` re-adds ``vaeloom_app`` to ``p_webhook_deliveries_service``
only to match the exact pre-0081 state in disposable rollback tests).
"""

from __future__ import annotations

import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0081"
down_revision: Union[str, None] = "0080"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EXEMPT_TABLES = frozenset({"alembic_version"})

_TARGET_CALL = re.compile(r"(current_setting|auth\.\w+)\s*\(", re.I)
_WRAPPED_CALL = re.compile(r"\(\s*SELECT\s+((?:current_setting|auth\.\w+)\s*\()", re.I)


def _existing_roles(bind, candidates: Sequence[str]) -> list[str]:
    rows = bind.execute(
        sa.text("SELECT rolname FROM pg_roles WHERE rolname = ANY(:roles)"),
        {"roles": list(candidates)},
    ).fetchall()
    found = {r[0] for r in rows}
    return [c for c in candidates if c in found]


def _table_exists(bind, table_name: str) -> bool:
    return bool(
        bind.execute(
            sa.text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = :t"
            ),
            {"t": table_name},
        ).scalar()
    )


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _find_matching_paren(expr: str, open_idx: int) -> int:
    depth = 0
    in_str = False
    i = open_idx
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch == "'":
            if in_str and i + 1 < n and expr[i + 1] == "'":
                i += 2
                continue
            in_str = not in_str
        elif not in_str:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    raise ValueError(f"Unbalanced parentheses in policy expression: {expr!r}")


def _wrap_initplan(expr: str) -> str:
    """Wrap bare ``current_setting(...)`` / ``auth.<fn>(...)`` in ``(SELECT ...)``.

    Idempotent: skips calls already immediately preceded by ``(SELECT ``.
    """
    out: list[str] = []
    i = 0
    n = len(expr)
    while i < n:
        m = _TARGET_CALL.search(expr, i)
        if not m:
            out.append(expr[i:])
            break
        start = m.start()
        prefix = expr[:start].rstrip()
        already_wrapped = bool(re.search(r"\(\s*SELECT$", prefix, re.I))
        end_idx = _find_matching_paren(expr, m.end() - 1)
        call_sql = expr[start : end_idx + 1]
        out.append(expr[i:start])
        if already_wrapped:
            out.append(call_sql)
        else:
            out.append(f"(SELECT {call_sql})")
        i = end_idx + 1
    return "".join(out)


def _unwrap_initplan(expr: str) -> str:
    """Inverse of ``_wrap_initplan`` for clean rollback."""
    out: list[str] = []
    i = 0
    n = len(expr)
    while i < n:
        m = _WRAPPED_CALL.search(expr, i)
        if not m:
            out.append(expr[i:])
            break
        start = m.start()
        open_paren = m.end() - 1
        call_end = _find_matching_paren(expr, open_paren)
        # Skip optional PostgreSQL catalog-generated alias (e.g. `AS current_setting`
        # or `AS uid`), trailing whitespace, then the outer ')'.
        outer_end = call_end + 1
        alias_match = re.match(r"\s+AS\s+[A-Za-z_][A-Za-z0-9_]*", expr[outer_end:], re.I)
        if alias_match:
            outer_end += alias_match.end()
        while outer_end < n and expr[outer_end].isspace():
            outer_end += 1
        if outer_end < n and expr[outer_end] == ")":
            out.append(expr[i:start])
            out.append(expr[m.start(1) : call_end + 1])
            i = outer_end + 1
        else:
            out.append(expr[i : call_end + 1])
            i = call_end + 1
    return "".join(out)


def _rewrite_all_public_policies(bind, *, wrap: bool) -> None:
    fn = _wrap_initplan if wrap else _unwrap_initplan
    rows = bind.execute(
        sa.text(
            "SELECT tablename, policyname, qual, with_check "
            "FROM pg_policies "
            "WHERE schemaname = 'public' "
            "ORDER BY tablename, policyname"
        )
    ).fetchall()
    for tablename, policyname, qual, with_check in rows:
        new_qual = fn(qual) if qual is not None else None
        new_check = fn(with_check) if with_check is not None else None
        if new_qual == qual and new_check == with_check:
            continue
        clauses: list[str] = []
        if new_qual is not None and new_qual != qual:
            clauses.append(f"USING ({new_qual})")
        if new_check is not None and new_check != with_check:
            clauses.append(f"WITH CHECK ({new_check})")
        if not clauses:
            continue
        stmt = (
            f"ALTER POLICY {_quote_ident(policyname)} "
            f"ON public.{_quote_ident(tablename)} "
            + " ".join(clauses)
        )
        bind.execute(sa.text(stmt))


def _invite_role_guard(bind) -> str:
    """Restrict merged invitation branches to the original 0072 role set.

    Uses ``pg_has_role(current_user, role, 'member')`` to preserve PostgreSQL
    role-membership semantics (matching ``TO postgres, service_role, vaeloom_app``)
    without widening the invitation branch to ``PUBLIC`` or re-introducing
    separate overlapping permissive policies.
    """
    roles = _existing_roles(bind, ["postgres", "service_role", "vaeloom_app"])
    if not roles:
        return "false"
    checks = [f"pg_has_role(current_user, '{r}', 'member')" for r in roles]
    return "(" + " OR ".join(checks) + ")"


def _consolidate_overlapping_policies_upgrade(bind) -> None:
    invite_guard = _invite_role_guard(bind)
    # 1. marketplace_reviews: remove SELECT overlap between
    #    p_marketplace_reviews_select and p_marketplace_reviews_user (FOR ALL).
    if _table_exists(bind, "marketplace_reviews"):
        auth_roles = _existing_roles(bind, ["authenticated"])
        if auth_roles:
            role_sql = ", ".join(_quote_ident(r) for r in auth_roles)
            has_auth_uid = bool(
                bind.execute(
                    sa.text(
                        "SELECT 1 FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'auth' AND p.proname = 'uid'"
                    )
                ).scalar()
            )
            if has_auth_uid:
                pred = (
                    "(user_id = (SELECT auth.uid())) OR "
                    "((user_id)::text = NULLIF((SELECT current_setting('app.user_id'::text, true)), ''::text))"
                )
            else:
                pred = (
                    "(user_id)::text = NULLIF((SELECT current_setting('app.user_id'::text, true)), ''::text)"
                )
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_marketplace_reviews_user ON public.marketplace_reviews"
                )
            )
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_marketplace_reviews_user_insert ON public.marketplace_reviews"
                )
            )
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_marketplace_reviews_user_update ON public.marketplace_reviews"
                )
            )
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_marketplace_reviews_user_delete ON public.marketplace_reviews"
                )
            )
            bind.execute(
                sa.text(
                    f"CREATE POLICY p_marketplace_reviews_user_insert "
                    f"ON public.marketplace_reviews FOR INSERT TO {role_sql} "
                    f"WITH CHECK ({pred})"
                )
            )
            bind.execute(
                sa.text(
                    f"CREATE POLICY p_marketplace_reviews_user_update "
                    f"ON public.marketplace_reviews FOR UPDATE TO {role_sql} "
                    f"USING ({pred}) WITH CHECK ({pred})"
                )
            )
            bind.execute(
                sa.text(
                    f"CREATE POLICY p_marketplace_reviews_user_delete "
                    f"ON public.marketplace_reviews FOR DELETE TO {role_sql} "
                    f"USING ({pred})"
                )
            )

    # 2. webhook_deliveries: remove vaeloom_app from p_webhook_deliveries_service
    #    (it granted USING (true) to vaeloom_app alongside p_webhook_deliveries_tenant,
    #    defeating tenant isolation) and scope p_webhook_deliveries_tenant to vaeloom_app.
    if _table_exists(bind, "webhook_deliveries"):
        svc_roles = _existing_roles(bind, ["postgres", "service_role"])
        app_roles = _existing_roles(bind, ["vaeloom_app"])
        if svc_roles:
            svc_sql = ", ".join(_quote_ident(r) for r in svc_roles)
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_webhook_deliveries_service ON public.webhook_deliveries"
                )
            )
            bind.execute(
                sa.text(
                    f"CREATE POLICY p_webhook_deliveries_service "
                    f"ON public.webhook_deliveries FOR ALL TO {svc_sql} "
                    f"USING (true) WITH CHECK (true)"
                )
            )
        if app_roles:
            app_sql = ", ".join(_quote_ident(r) for r in app_roles)
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_webhook_deliveries_tenant ON public.webhook_deliveries"
                )
            )
            tenant_pred = (
                "EXISTS (SELECT 1 FROM public.webhooks w "
                "WHERE w.id = webhook_deliveries.webhook_id "
                "AND (w.tenant_id)::text = NULLIF((SELECT current_setting('app.tenant_id'::text, true)), ''::text))"
            )
            bind.execute(
                sa.text(
                    f"CREATE POLICY p_webhook_deliveries_tenant "
                    f"ON public.webhook_deliveries FOR ALL TO {app_sql} "
                    f"USING ({tenant_pred}) WITH CHECK ({tenant_pred})"
                )
            )

    # 3. workspace_users: merge p_workspace_users_accept_invite into
    #    p_workspace_users_write (single INSERT policy).
    if _table_exists(bind, "workspace_users") and _table_exists(
        bind, "workspace_invitations"
    ):
        bind.execute(
            sa.text(
                "DROP POLICY IF EXISTS p_workspace_users_accept_invite ON public.workspace_users"
            )
        )
        bind.execute(
            sa.text(
                "DROP POLICY IF EXISTS p_workspace_users_write ON public.workspace_users"
            )
        )
        bind.execute(
            sa.text(
                "CREATE POLICY p_workspace_users_write ON public.workspace_users FOR INSERT "
                "WITH CHECK ("
                "((app_workspace_owner(workspace_id))::text = "
                "NULLIF((SELECT current_setting('app.user_id'::text, true)), ''::text)) "
                f"OR ({invite_guard} AND EXISTS (SELECT 1 FROM public.workspace_invitations i "
                "WHERE i.workspace_id = workspace_users.workspace_id "
                "AND i.tenant_id = (NULLIF((SELECT current_setting('app.tenant_id'::text, true)), ''::text))::uuid "
                "AND (i.status)::text = 'accepted'::text "
                "AND lower((i.email)::text) = ("
                "SELECT lower((u.email)::text) FROM public.users u "
                "WHERE (u.id)::text = NULLIF((SELECT current_setting('app.user_id'::text, true)), ''::text)"
                "))))"
            )
        )

    # 4. workspaces: split p_workspaces_write (FOR ALL) into INSERT/UPDATE/DELETE
    #    and merge p_workspaces_accept_invite into p_workspaces_select.
    if _table_exists(bind, "workspaces"):
        owner_pred = (
            "(user_id)::text = NULLIF((SELECT current_setting('app.user_id'::text, true)), ''::text)"
        )
        bind.execute(
            sa.text("DROP POLICY IF EXISTS p_workspaces_write ON public.workspaces")
        )
        bind.execute(
            sa.text("DROP POLICY IF EXISTS p_workspaces_insert ON public.workspaces")
        )
        bind.execute(
            sa.text("DROP POLICY IF EXISTS p_workspaces_update ON public.workspaces")
        )
        bind.execute(
            sa.text("DROP POLICY IF EXISTS p_workspaces_delete ON public.workspaces")
        )
        bind.execute(
            sa.text(
                f"CREATE POLICY p_workspaces_insert ON public.workspaces FOR INSERT "
                f"WITH CHECK ({owner_pred})"
            )
        )
        bind.execute(
            sa.text(
                f"CREATE POLICY p_workspaces_update ON public.workspaces FOR UPDATE "
                f"USING ({owner_pred}) WITH CHECK ({owner_pred})"
            )
        )
        bind.execute(
            sa.text(
                f"CREATE POLICY p_workspaces_delete ON public.workspaces FOR DELETE "
                f"USING ({owner_pred})"
            )
        )
        if _table_exists(bind, "workspace_invitations"):
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_workspaces_accept_invite ON public.workspaces"
                )
            )
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_workspaces_select ON public.workspaces"
                )
            )
            bind.execute(
                sa.text(
                    "CREATE POLICY p_workspaces_select ON public.workspaces FOR SELECT "
                    "USING ("
                    "((user_id)::text = NULLIF((SELECT current_setting('app.user_id'::text, true)), ''::text)) "
                    "OR (EXISTS (SELECT 1 FROM public.workspace_users m "
                    "WHERE m.workspace_id = workspaces.id "
                    "AND (m.user_id)::text = NULLIF((SELECT current_setting('app.user_id'::text, true)), ''::text))) "
                    f"OR ({invite_guard} AND EXISTS (SELECT 1 FROM public.workspace_invitations i "
                    "WHERE i.workspace_id = workspaces.id "
                    "AND (i.token_hash)::text = NULLIF((SELECT current_setting('app.lookup_token_hash'::text, true)), ''::text) "
                    "AND (i.status)::text = ANY (ARRAY['pending'::character varying, 'accepted'::character varying]::text[])))"
                    ")"
                )
            )


def _assert_posture(bind) -> None:
    # 1. Coverage: every public table (except alembic_version) has RLS + FORCE + >=1 policy.
    tables = [
        r[0]
        for r in bind.execute(
            sa.text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
                "ORDER BY table_name"
            )
        ).fetchall()
        if r[0] not in EXEMPT_TABLES
    ]
    rls_rows = bind.execute(
        sa.text(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, "
            "  (SELECT count(*) FROM pg_policies p WHERE p.schemaname = 'public' AND p.tablename = c.relname) AS pol_cnt "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r'"
        )
    ).fetchall()
    rls_map = {r[0]: (r[1], r[2], r[3]) for r in rls_rows}
    missing = [
        t
        for t in tables
        if t not in rls_map or not rls_map[t][0] or not rls_map[t][1] or rls_map[t][2] < 1
    ]
    if missing:
        raise RuntimeError(f"0081 RLS coverage assertion failed for: {missing}")

    # 2. webhook_deliveries service policy must never grant vaeloom_app.
    bad_wh = bind.execute(
        sa.text(
            "SELECT roles FROM pg_policies "
            "WHERE schemaname = 'public' AND tablename = 'webhook_deliveries' "
            "AND policyname = 'p_webhook_deliveries_service'"
        )
    ).scalar()
    if bad_wh and "vaeloom_app" in bad_wh:
        raise RuntimeError(
            "0081 assertion failed: p_webhook_deliveries_service still grants vaeloom_app"
        )

    # 3. No remaining unwrapped current_setting(...) / auth.<fn>(...) calls in public policies.
    unwrapped: list[str] = []
    for tablename, policyname, qual, with_check in bind.execute(
        sa.text(
            "SELECT tablename, policyname, qual, with_check "
            "FROM pg_policies WHERE schemaname = 'public'"
        )
    ).fetchall():
        for expr in (qual, with_check):
            if not expr:
                continue
            if _wrap_initplan(expr) != expr:
                unwrapped.append(f"{tablename}.{policyname}")
                break
    if unwrapped:
        raise RuntimeError(
            f"0081 assertion failed: unwrapped initplan calls remain in {unwrapped}"
        )


def upgrade() -> None:
    bind = op.get_bind()
    _consolidate_overlapping_policies_upgrade(bind)
    _rewrite_all_public_policies(bind, wrap=True)
    _assert_posture(bind)


def downgrade() -> None:
    bind = op.get_bind()
    _rewrite_all_public_policies(bind, wrap=False)

    if _table_exists(bind, "workspaces"):
        bind.execute(
            sa.text("DROP POLICY IF EXISTS p_workspaces_insert ON public.workspaces")
        )
        bind.execute(
            sa.text("DROP POLICY IF EXISTS p_workspaces_update ON public.workspaces")
        )
        bind.execute(
            sa.text("DROP POLICY IF EXISTS p_workspaces_delete ON public.workspaces")
        )
        bind.execute(
            sa.text("DROP POLICY IF EXISTS p_workspaces_select ON public.workspaces")
        )
        bind.execute(
            sa.text(
                "CREATE POLICY p_workspaces_write ON public.workspaces FOR ALL "
                "USING ((user_id)::text = NULLIF(current_setting('app.user_id'::text, true), ''::text)) "
                "WITH CHECK ((user_id)::text = NULLIF(current_setting('app.user_id'::text, true), ''::text))"
            )
        )
        bind.execute(
            sa.text(
                "CREATE POLICY p_workspaces_select ON public.workspaces FOR SELECT "
                "USING (((user_id)::text = NULLIF(current_setting('app.user_id'::text, true), ''::text)) "
                "OR (EXISTS (SELECT 1 FROM public.workspace_users m "
                "WHERE m.workspace_id = workspaces.id "
                "AND (m.user_id)::text = NULLIF(current_setting('app.user_id'::text, true), ''::text))))"
            )
        )
        if _table_exists(bind, "workspace_invitations"):
            app_roles = _existing_roles(bind, ["postgres", "service_role", "vaeloom_app"])
            if app_roles:
                role_sql = ", ".join(_quote_ident(r) for r in app_roles)
                bind.execute(
                    sa.text(
                        f"CREATE POLICY p_workspaces_accept_invite ON public.workspaces "
                        f"FOR SELECT TO {role_sql} "
                        f"USING (EXISTS (SELECT 1 FROM public.workspace_invitations i "
                        f"WHERE i.workspace_id = workspaces.id "
                        f"AND (i.token_hash)::text = NULLIF(current_setting('app.lookup_token_hash'::text, true), ''::text) "
                        f"AND (i.status)::text = ANY (ARRAY['pending'::character varying, 'accepted'::character varying]::text[])))"
                    )
                )

    if _table_exists(bind, "workspace_users"):
        bind.execute(
            sa.text(
                "DROP POLICY IF EXISTS p_workspace_users_write ON public.workspace_users"
            )
        )
        bind.execute(
            sa.text(
                "CREATE POLICY p_workspace_users_write ON public.workspace_users FOR INSERT "
                "WITH CHECK ((app_workspace_owner(workspace_id))::text = NULLIF(current_setting('app.user_id'::text, true), ''::text))"
            )
        )
        if _table_exists(bind, "workspace_invitations"):
            app_roles = _existing_roles(bind, ["postgres", "service_role", "vaeloom_app"])
            if app_roles:
                role_sql = ", ".join(_quote_ident(r) for r in app_roles)
                bind.execute(
                    sa.text(
                        f"CREATE POLICY p_workspace_users_accept_invite ON public.workspace_users "
                        f"FOR INSERT TO {role_sql} "
                        f"WITH CHECK (EXISTS (SELECT 1 FROM public.workspace_invitations i "
                        f"WHERE i.workspace_id = workspace_users.workspace_id "
                        f"AND i.tenant_id = (NULLIF(current_setting('app.tenant_id'::text, true), ''::text))::uuid "
                        f"AND (i.status)::text = 'accepted'::text "
                        f"AND lower((i.email)::text) = ("
                        f"SELECT lower((u.email)::text) FROM public.users u "
                        f"WHERE (u.id)::text = NULLIF(current_setting('app.user_id'::text, true), ''::text))))"
                    )
                )

    if _table_exists(bind, "webhook_deliveries"):
        all_roles = _existing_roles(bind, ["postgres", "service_role", "vaeloom_app"])
        if all_roles:
            role_sql = ", ".join(_quote_ident(r) for r in all_roles)
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_webhook_deliveries_service ON public.webhook_deliveries"
                )
            )
            bind.execute(
                sa.text(
                    f"CREATE POLICY p_webhook_deliveries_service ON public.webhook_deliveries "
                    f"FOR ALL TO {role_sql} USING (true) WITH CHECK (true)"
                )
            )
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_webhook_deliveries_tenant ON public.webhook_deliveries"
                )
            )
            bind.execute(
                sa.text(
                    f"CREATE POLICY p_webhook_deliveries_tenant ON public.webhook_deliveries "
                    f"FOR ALL TO {role_sql} "
                    f"USING (EXISTS (SELECT 1 FROM public.webhooks w "
                    f"WHERE w.id = webhook_deliveries.webhook_id "
                    f"AND (w.tenant_id)::text = NULLIF(current_setting('app.tenant_id'::text, true), ''::text))) "
                    f"WITH CHECK (EXISTS (SELECT 1 FROM public.webhooks w "
                    f"WHERE w.id = webhook_deliveries.webhook_id "
                    f"AND (w.tenant_id)::text = NULLIF(current_setting('app.tenant_id'::text, true), ''::text)))"
                )
            )

    if _table_exists(bind, "marketplace_reviews"):
        auth_roles = _existing_roles(bind, ["authenticated"])
        if auth_roles:
            role_sql = ", ".join(_quote_ident(r) for r in auth_roles)
            has_auth_uid = bool(
                bind.execute(
                    sa.text(
                        "SELECT 1 FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'auth' AND p.proname = 'uid'"
                    )
                ).scalar()
            )
            pred = (
                "(user_id = auth.uid()) OR ((user_id)::text = NULLIF(current_setting('app.user_id'::text, true), ''::text))"
                if has_auth_uid
                else "(user_id)::text = NULLIF(current_setting('app.user_id'::text, true), ''::text)"
            )
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_marketplace_reviews_user_insert ON public.marketplace_reviews"
                )
            )
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_marketplace_reviews_user_update ON public.marketplace_reviews"
                )
            )
            bind.execute(
                sa.text(
                    "DROP POLICY IF EXISTS p_marketplace_reviews_user_delete ON public.marketplace_reviews"
                )
            )
            bind.execute(
                sa.text(
                    f"CREATE POLICY p_marketplace_reviews_user ON public.marketplace_reviews "
                    f"FOR ALL TO {role_sql} USING ({pred}) WITH CHECK ({pred})"
                )
            )
