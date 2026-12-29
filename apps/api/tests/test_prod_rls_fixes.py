"""Regression tests for production PostgreSQL FORCE RLS bugs (Sentry 2026-12-29).

- VAELOOM-API-3: GET /api/v1/auth/me (first-time Supabase OAuth user) must
  provision a personal tenant via tenant_provisioner (setting app.lookup_slug
  before INSERT ... RETURNING so p_tenants_select allows the RETURNING row)
  and read tenant/onboarding before db.commit().
- VAELOOM-API-5: auth_service.signup() must NOT call db.refresh(user) after
  db.commit(), because commit() clears transaction-scoped (is_local=true) GUCs.
- VAELOOM-API-6: _get_or_create_vault_connector() must set Connector.tenant_id
  from the workspace owner's tenant_id so PG FORCE RLS WITH CHECK passes.
"""

from __future__ import annotations

import ast
import pathlib
import uuid

import jwt
import pytest
from httpx import AsyncClient

from api.config import settings
from api.models.schema import Tenant, User, Workspace
from api.routers.vault_sync import _get_or_create_vault_connector

API_SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "api"


def test_signup_does_not_refresh_user_after_commit():
    """VAELOOM-API-5: validate PublicUser before db.commit(), never refresh after."""
    src = (API_SRC / "services" / "auth_service.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    signup_fn = None
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "signup":
            signup_fn = node
            break
    assert signup_fn is not None

    commit_lines = []
    refresh_lines = []
    for node in ast.walk(signup_fn):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "db"
        ):
            if node.func.attr == "commit":
                commit_lines.append(node.lineno)
            elif node.func.attr == "refresh":
                refresh_lines.append(node.lineno)

    assert commit_lines, "Expected signup() to call db.commit()"
    assert all(r < min(commit_lines) for r in refresh_lines), (
        f"db.refresh() called at lines {refresh_lines} after db.commit() at {commit_lines}"
    )


def test_auth_me_queries_tenant_and_onboarding_before_commit():
    """VAELOOM-API-3 follow-up: tenant and onboarding reads stay inside the scoped tx."""
    src = (API_SRC / "routers" / "auth.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    me_fn = None
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "me":
            me_fn = node
            break
    assert me_fn is not None

    commit_lines = [
        node.lineno
        for node in ast.walk(me_fn)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "db"
        and node.func.attr == "commit"
    ]
    tenant_get_lines = [
        node.lineno
        for node in ast.walk(me_fn)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and len(node.args) >= 1
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == "Tenant"
    ]
    onboarding_select_lines = [
        node.lineno
        for node in ast.walk(me_fn)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "select"
        and len(node.args) >= 1
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == "OnboardingState"
    ]
    assert commit_lines, "Expected me() to call db.commit()"
    assert tenant_get_lines, "Expected me() to read Tenant"
    assert onboarding_select_lines, "Expected me() to read OnboardingState"
    assert all(ln < min(commit_lines) for ln in tenant_get_lines), (
        f"db.get(Tenant, ...) at {tenant_get_lines} ran after db.commit() at {commit_lines}"
    )
    assert all(ln < min(commit_lines) for ln in onboarding_select_lines), (
        f"select(OnboardingState) at {onboarding_select_lines} ran after db.commit() at {commit_lines}"
    )


@pytest.mark.asyncio
async def test_auth_me_first_time_supabase_user_creates_personal_tenant(
    client: AsyncClient, db_session, monkeypatch
):
    """VAELOOM-API-3: first-time Supabase OAuth user gets an isolated personal tenant."""
    supa_secret = "test-supabase-jwt-secret-personal-tenant-12345"
    monkeypatch.setattr(settings, "supabase_jwt_secret", supa_secret)

    new_sub = str(uuid.uuid4())
    email = f"new_oauth_{uuid.uuid4().hex[:8]}@example.com"
    token = jwt.encode(
        {
            "sub": new_sub,
            "email": email,
            "role": "authenticated",
            "aud": "authenticated",
            "iss": "https://example.supabase.co/auth/v1",
            "exp": 9999999999,
            "iat": 1000000000,
            "email_verified": True,
            "user_metadata": {"full_name": "First Time OAuth"},
        },
        supa_secret,
        algorithm="HS256",
    )

    resp = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert data["user"]["email"] == email
    assert data["tenant_id"] is not None
    assert data["tenant_kind"] == "personal"
    assert data["tenant_slug"] != "default"
    assert len(data["workspaces"]) >= 1

    # Verify DB row matches response
    tenant = await db_session.get(Tenant, uuid.UUID(data["tenant_id"]))
    assert tenant is not None
    assert tenant.kind == "personal"


@pytest.mark.asyncio
async def test_vault_sync_connector_sets_owner_tenant_id(db_session):
    """VAELOOM-API-6: _get_or_create_vault_connector populates Connector.tenant_id."""
    tenant = Tenant(name="Vault Tenant", slug=f"vault-t-{uuid.uuid4().hex[:6]}", kind="personal")
    db_session.add(tenant)
    await db_session.flush()

    owner = User(
        id=uuid.uuid4(),
        email=f"vault_owner_{uuid.uuid4().hex[:6]}@example.com",
        display_name="Vault Owner",
        tenant_id=tenant.id,
        auth_provider="email",
        status="ACTIVE",
    )
    db_session.add(owner)
    await db_session.flush()

    ws = Workspace(id=uuid.uuid4(), user_id=owner.id, name="Vault WS")
    db_session.add(ws)
    await db_session.flush()

    connector = await _get_or_create_vault_connector(ws.id, db_session)
    assert connector.workspace_id == ws.id
    assert connector.tenant_id == tenant.id
    assert connector.type == "vault_sync"

    # Second call returns the same row idempotently
    again = await _get_or_create_vault_connector(ws.id, db_session)
    assert again.id == connector.id
