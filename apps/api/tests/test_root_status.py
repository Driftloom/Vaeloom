"""Tests for the unauthenticated public GET / status endpoint."""

from __future__ import annotations

import httpx
import pytest

from api.config import settings
from api.main import app
from api.middleware.auth import PUBLIC_PATHS


@pytest.mark.asyncio
async def test_root_status_is_public(monkeypatch: pytest.MonkeyPatch):
    assert "/" in PUBLIC_PATHS
    monkeypatch.delenv("FRONTEND_URL", raising=False)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.get("/")

    assert res.status_code == 200
    body = res.json()
    assert body["service"] == settings.service_name
    assert body["status"] == "ok"
    assert body["version"] == settings.service_version
    assert body["health"] == "/health"
    assert "web" not in body


@pytest.mark.asyncio
async def test_root_status_includes_frontend_url_when_configured(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("FRONTEND_URL", "https://vaeloom.vercel.app/")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.get("/")

    assert res.status_code == 200
    assert res.json()["web"] == "https://vaeloom.vercel.app"
