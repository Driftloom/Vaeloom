"""Regression tests for critical/high CodeQL security fixes."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from api.clients.job_board_client import JobBoardClient
from api.orchestrator import state as state_mod
from api.services.profile_service import ProfileService
from api.services.resume_templates import ResumeTemplateRegistry
from api.utils.sanitize import sanitize_text


@pytest.mark.asyncio
async def test_import_linkedin_rejects_ssrf_and_substring_hosts():
    svc = ProfileService()
    for bad in [
        "https://evil-linkedin.com/in/alice",
        "https://www.linkedin.com.evil.com/in/alice",
        "https://www.linkedin.com@evil.com/in/alice",
        "http://www.linkedin.com/in/alice",
    ]:
        class FakeBody:
            linkedin_url = bad
            workspace_id = "00000000-0000-0000-0000-000000000001"

        with pytest.raises(HTTPException) as exc:
            await svc.import_from_linkedin("00000000-0000-0000-0000-000000000001", FakeBody(), None)
        assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_get_avatar_rejects_path_traversal():
    svc = ProfileService()
    assert await svc.get_avatar("../../etc/passwd") is None


@pytest.mark.asyncio
async def test_job_board_client_exact_rapidapi_host_matching(monkeypatch):
    captured = {}

    class FakeResp:
        status_code = 200
        text = "{}"

        def json(self):
            return {"data": []}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None, headers=None):
            captured["url"] = url
            captured["headers"] = headers or {}
            return FakeResp()

    monkeypatch.setattr("api.clients.job_board_client.httpx.AsyncClient", FakeClient)

    for spoof in ["https://evil.com/rapidapi.com", "https://rapidapi.com.evil.com/v1"]:
        client = JobBoardClient(api_url=spoof, api_key="test-key")
        await client.search_jobs(["python"])
        assert "X-RapidAPI-Key" not in captured["headers"]
        assert "X-RapidAPI-Host" not in captured["headers"]

    real = JobBoardClient(api_url="https://jsearch.p.rapidapi.com", api_key="test-key")
    await real.search_jobs(["python"])
    assert captured["headers"]["X-RapidAPI-Key"] == "test-key"
    assert captured["headers"]["X-RapidAPI-Host"] == "jsearch.p.rapidapi.com"


def test_resume_template_typst_rejects_traversal_slug(monkeypatch):
    registry = ResumeTemplateRegistry()

    class FakeTpl:
        def model_dump(self):
            return {}

    monkeypatch.setattr(registry, "get_template", lambda _slug: FakeTpl())
    with pytest.raises(ValueError, match="Invalid resume template slug"):
        registry.render_resume_typst("../../etc/passwd", {})


def test_sanitize_text_strips_script_nested_and_handlers():
    assert "alert" not in sanitize_text("<script>alert(1)</script>hello")
    assert "alert" not in sanitize_text("<<script>script>alert(1)<</script>/script>safe")
    assert "alert" not in sanitize_text('<img src=x onerror="alert(1)">ok')
    assert sanitize_text("Clean text 123") == "Clean text 123"


@pytest.mark.asyncio
async def test_load_or_create_state_rejects_path_traversal(monkeypatch):
    class EmptyStore:
        async def load(self, _rid, _ws):
            return None

    monkeypatch.setattr(state_mod, "get_state_store", lambda: EmptyStore())
    st = await state_mod.load_or_create_state("../../secret", "ws-1")
    assert st.request_id == "../../secret"
