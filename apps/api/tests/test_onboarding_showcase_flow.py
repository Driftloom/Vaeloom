"""The onboarding flow a first-time user actually walks.

These tests pin the contracts the wizard depends on:

- `/auth/me` states the first-login fact instead of the client guessing it.
- Progress is server-owned, weighted, and can never be inflated by a skip.
- Deferring a step records a deferral, not a completion.
- What the user types on the profile and workspace steps is really persisted.
- The resume upload answers with a structural scan, not only a skill list.
"""

import io
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from api.models.schema import OnboardingState, User


async def _signup(client: AsyncClient, email: str, display_name: str) -> tuple[str, dict]:
    res = await client.post(
        "/api/v1/auth/signup",
        json={
            "email": email,
            "password": "StrongPassword123!",
            "display_name": display_name,
        },
    )
    assert res.status_code == 201
    body = res.json()
    return body["access_token"], body["user"]


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_me_reports_first_login_until_onboarding_completes(client: AsyncClient):
    token, user = await _signup(
        client, f"first-login-{uuid.uuid4().hex[:8]}@vaeloom.test", "First Login"
    )

    me = await client.get("/api/v1/auth/me", headers=_headers(token))
    assert me.status_code == 200
    assert me.json()["onboarding_required"] is True
    assert me.json()["onboarding_completed"] is False

    for step in ("WORKSPACE", "RESUME", "CONNECTORS"):
        res = await client.post(
            "/api/v1/onboarding/step",
            json={"step": step, "step_data": {}},
            headers=_headers(token),
        )
        assert res.status_code == 200

    complete = await client.post(
        "/api/v1/onboarding/complete",
        json={"final_data": {}},
        headers=_headers(token),
    )
    assert complete.status_code == 200

    me_after = await client.get("/api/v1/auth/me", headers=_headers(token))
    assert me_after.status_code == 200
    assert me_after.json()["onboarding_required"] is False
    assert me_after.json()["onboarding_completed"] is True
    assert me_after.json()["user"]["id"] == user["id"]


@pytest.mark.asyncio
async def test_me_grandfathers_accounts_without_an_enrollment_row(
    client: AsyncClient, db_session
):
    token, user = await _signup(
        client, f"legacy-{uuid.uuid4().hex[:8]}@vaeloom.test", "Legacy User"
    )

    # An account created before onboarding existed has no enrollment row.
    await db_session.execute(
        delete(OnboardingState).where(OnboardingState.user_id == uuid.UUID(user["id"]))
    )
    await db_session.commit()

    me = await client.get("/api/v1/auth/me", headers=_headers(token))
    assert me.status_code == 200
    assert me.json()["onboarding_required"] is False
    assert me.json()["onboarding_completed"] is True


@pytest.mark.asyncio
async def test_reset_without_an_enrollment_row_still_returns_to_profile(
    client: AsyncClient, db_session
):
    """Reset means PROFILE even when the account predates onboarding.

    The no-row branch used to delegate to get_or_create_state, which resumes a
    workspace owner at RESUME with WORKSPACE already completed - the opposite
    of what /reset promises. A grandfathered account (one with a workspace and
    no enrollment row) hit that branch on every first reset.
    """
    token, user = await _signup(
        client, f"reset-{uuid.uuid4().hex[:8]}@vaeloom.test", "Reset User"
    )

    await db_session.execute(
        delete(OnboardingState).where(OnboardingState.user_id == uuid.UUID(user["id"]))
    )
    await db_session.commit()

    reset = await client.post("/api/v1/onboarding/reset", headers=_headers(token))
    assert reset.status_code == 200

    data = reset.json()
    assert data["current_step"] == "PROFILE"
    assert data["completed_steps"] == []
    assert data["is_completed"] is False
    assert data["step_data"] == {}
    # Reusing get_or_create_state's resolution keeps the row attached to the
    # workspace the account already owns; a bare new row would lose that link.
    assert data["workspace_id"] is not None


@pytest.mark.asyncio
async def test_progress_is_weighted_and_a_skip_never_inflates_it(client: AsyncClient):
    token, _ = await _signup(
        client, f"progress-{uuid.uuid4().hex[:8]}@vaeloom.test", "Progress User"
    )

    initial = await client.get("/api/v1/onboarding", headers=_headers(token))
    assert initial.status_code == 200
    state = initial.json()
    assert state["progress"]["earned_pct"] == 0
    assert state["progress"]["market_ready"] is False
    assert [step["id"] for step in state["steps"]] == [
        "PROFILE",
        "WORKSPACE",
        "RESUME",
        "CONNECTORS",
    ]
    assert state["progress"]["total_weight"] == 100

    profile = await client.post(
        "/api/v1/onboarding/step",
        json={
            "step": "WORKSPACE",
            "step_data": {"displayName": "Progress User", "jobTitle": "Engineer"},
        },
        headers=_headers(token),
    )
    assert profile.status_code == 200
    assert profile.json()["progress"]["earned_pct"] == 25

    # Defer the workspace step. It must land in skipped_steps, not in
    # completed_steps, and the headline percentage must not move.
    skipped_workspace = await client.post(
        "/api/v1/onboarding/step",
        json={"step": "RESUME", "step_data": {}, "skip": True},
        headers=_headers(token),
    )
    assert skipped_workspace.status_code == 200
    skipped_state = skipped_workspace.json()
    assert skipped_state["progress"]["earned_pct"] == 25
    assert "WORKSPACE" in skipped_state["progress"]["skipped_steps"]
    assert "WORKSPACE" not in skipped_state["completed_steps"]
    assert "WORKSPACE" in skipped_state["progress"]["required_remaining"]

    resume = await client.post(
        "/api/v1/onboarding/step",
        json={"step": "CONNECTORS", "step_data": {"skills": "Python, FastAPI"}},
        headers=_headers(token),
    )
    assert resume.status_code == 200
    assert resume.json()["progress"]["earned_pct"] == 60
    assert resume.json()["progress"]["market_ready"] is False

    # The final step is optional, so deferring it still closes the enrollment -
    # but it must not be recorded as completed.
    complete = await client.post(
        "/api/v1/onboarding/complete",
        json={"final_data": {}, "skip": True},
        headers=_headers(token),
    )
    assert complete.status_code == 200
    final = complete.json()
    assert final["is_completed"] is True
    assert "CONNECTORS" not in final["completed_steps"]
    assert "CONNECTORS" in final["progress"]["skipped_steps"]
    assert final["progress"]["earned_pct"] == 60
    assert final["progress"]["market_ready"] is False


@pytest.mark.asyncio
async def test_profile_and_workspace_steps_persist_what_the_user_typed(
    client: AsyncClient, db_session
):
    token, user = await _signup(
        client, f"side-effects-{uuid.uuid4().hex[:8]}@vaeloom.test", "Signup Name"
    )

    workspaces_before = await client.get("/api/v1/workspaces", headers=_headers(token))
    assert workspaces_before.status_code == 200
    workspace = workspaces_before.json()[0]
    assert workspace["name"] == "Signup Name's Workspace"

    profile = await client.post(
        "/api/v1/onboarding/step",
        json={
            "step": "WORKSPACE",
            "step_data": {"displayName": "Alex Demo", "jobTitle": "Staff Engineer"},
        },
        headers=_headers(token),
    )
    assert profile.status_code == 200

    me = await client.get("/api/v1/auth/me", headers=_headers(token))
    assert me.json()["user"]["display_name"] == "Alex Demo"

    stored = await db_session.execute(
        select(User).where(User.id == uuid.UUID(user["id"]))
    )
    assert stored.scalar_one().job_title == "Staff Engineer"

    renamed = await client.post(
        "/api/v1/onboarding/step",
        json={"step": "RESUME", "step_data": {"workspaceName": "Demo Workspace"}},
        headers=_headers(token),
    )
    assert renamed.status_code == 200

    workspaces_after = await client.get("/api/v1/workspaces", headers=_headers(token))
    assert workspaces_after.status_code == 200
    assert workspaces_after.json()[0]["name"] == "Demo Workspace"


@pytest.mark.asyncio
async def test_resume_upload_returns_a_structural_scan(client: AsyncClient):
    token, _ = await _signup(
        client, f"scan-{uuid.uuid4().hex[:8]}@vaeloom.test", "Scan User"
    )

    resume = (
        "Alex Demo\n"
        "alex.demo@example.com\n"
        "Experience: Staff Engineer at Example Corp\n"
        "Education: BS Computer Science, Example University\n"
        "Skills: Python, FastAPI, Docker, Kubernetes\n"
    )
    upload = await client.post(
        "/api/v1/onboarding/resume",
        headers=_headers(token),
        files={"file": ("resume.txt", io.BytesIO(resume.encode()), "text/plain")},
    )
    assert upload.status_code == 200
    body = upload.json()

    scan = body["scan"]
    assert scan is not None
    assert scan["score"] == 100
    assert [check["id"] for check in scan["checks"]] == [
        "contact",
        "experience",
        "education",
        "skills",
    ]
    assert all(check["passed"] for check in scan["checks"])
    assert "Python" in scan["matched_keywords"]
    assert scan["word_count"] > 0
    # A parsed resume is evidence for the step, so the server marks it done
    # even before the client submits the transition.
    assert "RESUME" in body["state"]["completed_steps"]
