"""SP-08c tests: live provider model discovery, metadata enrichment, caching, and zero-key honesty."""

from __future__ import annotations

import types
import uuid

import httpx
import pytest

from api.services import model_discovery_service as mds
from api.services.provider_key_service import provider_key_service


def _empty_settings(**overrides):
    defaults = {
        "service_environment": "local",
        "llm_provider": "groq",
        "llm_api_key": "",
        "llm_model": "",
        "openai_api_key": "",
        "anthropic_api_key": "",
        "gemini_api_key": "",
        "openrouter_api_key": "",
        "groq_api_key": "",
        "mistral_api_key": "",
        "ollama_api_key": "",
        "ollama_base_url": "https://ollama.com",
    }
    defaults.update(overrides)
    return types.SimpleNamespace(**defaults)


def _fake_resp(status_code: int, payload: dict) -> httpx.Response:
    return httpx.Response(status_code=status_code, json=payload)


class _FakeAsyncClient:
    def __init__(self, routes: dict[str, httpx.Response], calls: list[str] | None = None):
        self._routes = routes
        self._calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url: str, headers=None, params=None):
        if self._calls is not None:
            self._calls.append(url)
        for prefix, resp in self._routes.items():
            if url.startswith(prefix):
                return resp
        return _fake_resp(404, {})


@pytest.fixture(autouse=True)
def _reset_caches():
    mds.invalidate_model_discovery_cache()
    mds._metadata_cache = None
    yield
    mds.invalidate_model_discovery_cache()
    mds._metadata_cache = None


@pytest.mark.asyncio
async def test_zero_keys_returns_empty_honestly_despite_default_ollama_url():
    payload = await mds.discover_models_payload(settings=_empty_settings())
    assert payload["models"] == []
    assert payload["total"] == 0
    assert payload["connectedProviderCount"] == 0
    assert payload["defaultModel"] is None
    assert all(p["status"] == "missing_key" for p in payload["providers"])


@pytest.mark.asyncio
async def test_openrouter_openai_google_anthropic_groq_mistral_live_discovery(monkeypatch):
    routes = {
        "https://models.dev/api.json": _fake_resp(
            200,
            {
                "openai": {
                    "models": {
                        "gpt-4o": {
                            "id": "gpt-4o",
                            "name": "GPT-4o",
                            "limit": {"context": 128000},
                            "cost": {"input": 2.5, "output": 10.0},
                            "reasoning": False,
                            "tool_call": True,
                        }
                    }
                }
            },
        ),
        "https://openrouter.ai/api/v1/models": _fake_resp(
            200,
            {
                "data": [
                    {
                        "id": "deepseek/deepseek-r1:free",
                        "name": "DeepSeek R1 (free)",
                        "context_length": 64000,
                        "pricing": {"prompt": "0", "completion": "0"},
                        "supported_parameters": ["reasoning", "tools"],
                    },
                    {
                        "id": "openrouter/auto",
                        "name": "Auto Router",
                        "context_length": 200000,
                        "pricing": {"prompt": "-1", "completion": "-1"},
                        "supported_parameters": ["tools"],
                    },
                ]
            },
        ),
        "https://api.openai.com/v1/models": _fake_resp(
            200,
            {
                "data": [
                    {"id": "gpt-4o"},
                    {"id": "o3-mini"},
                    {"id": "text-embedding-3-small"},
                    {"id": "whisper-1"},
                ]
            },
        ),
        "https://api.anthropic.com/v1/models": _fake_resp(
            200,
            {
                "data": [{"id": "claude-3-7-sonnet-20250219", "display_name": "Claude 3.7 Sonnet"}],
                "has_more": False,
            },
        ),
        "https://generativelanguage.googleapis.com/v1beta/models": _fake_resp(
            200,
            {
                "models": [
                    {
                        "name": "models/gemini-2.5-pro",
                        "baseModelId": "gemini-2.5-pro",
                        "displayName": "Gemini 2.5 Pro",
                        "inputTokenLimit": 1048576,
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/text-embedding-004",
                        "supportedGenerationMethods": ["embedContent"],
                    },
                    {
                        "name": "models/gemini-2.5-flash-preview-tts",
                        "baseModelId": "gemini-2.5-flash-preview-tts",
                        "displayName": "Gemini 2.5 Flash Preview TTS",
                        "description": "Gemini 2.5 Flash Preview TTS",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/gemini-2.5-flash",
                        "baseModelId": "gemini-2.5-flash",
                        "displayName": "Gemini 2.5 Flash",
                        "description": "Gemini 2.5 Flash",
                        "inputTokenLimit": 1048576,
                        "supportedGenerationMethods": ["generateContent"],
                    },
                ]
            },
        ),
        "https://api.groq.com/openai/v1/models": _fake_resp(
            200,
            {
                "data": [
                    {"id": "llama-3.3-70b-versatile", "active": True, "context_window": 131072},
                    {"id": "deprecated-model", "active": False},
                ]
            },
        ),
        "https://api.mistral.ai/v1/models": _fake_resp(
            200,
            {"data": [{"id": "mistral-large-latest"}]},
        ),
    }
    monkeypatch.setattr(httpx, "AsyncClient", lambda **k: _FakeAsyncClient(routes))

    s = _empty_settings(
        openrouter_api_key="sk-or-test",
        openai_api_key="sk-openai-test",
        anthropic_api_key="sk-ant-test",
        gemini_api_key="AIza-test",
        groq_api_key="gsk-test",
        mistral_api_key="mis-test",
    )
    payload = await mds.discover_models_payload(settings=s)
    by_pair = {(m["provider"], m["id"]): m for m in payload["models"]}

    assert payload["connectedProviderCount"] == 6
    # Non-chat models excluded
    assert ("openai", "text-embedding-3-small") not in by_pair
    assert ("openai", "whisper-1") not in by_pair
    assert ("google", "text-embedding-004") not in by_pair
    assert ("google", "gemini-2.5-flash-preview-tts") not in by_pair
    assert ("groq", "deprecated-model") not in by_pair
    # Duplicate description matching displayName is stripped cleanly
    assert by_pair[("google", "gemini-2.5-flash")]["description"] == ""

    # OpenRouter free & dynamic sentinel pricing handled honestly
    r1 = by_pair[("openrouter", "deepseek/deepseek-r1:free")]
    assert r1["isFree"] is True
    assert r1["pricingKnown"] is True
    assert r1["supportsReasoningEffort"] is True
    assert r1["supportsTools"] is True
    auto = by_pair[("openrouter", "openrouter/auto")]
    assert auto["pricingKnown"] is False
    assert auto["costPer1kInput"] is None

    # OpenAI enriched from models.dev
    gpt4o = by_pair[("openai", "gpt-4o")]
    assert gpt4o["name"] == "GPT-4o"
    assert gpt4o["maxTokens"] == 128000
    assert gpt4o["pricingKnown"] is True
    assert gpt4o["supportsTools"] is True

    # Reasoning inferred for o3-mini / claude-3-7 / gemini-2.5
    assert by_pair[("openai", "o3-mini")]["supportsReasoningEffort"] is True
    assert by_pair[("anthropic", "claude-3-7-sonnet-20250219")]["name"] == "Claude 3.7 Sonnet"
    assert by_pair[("google", "gemini-2.5-pro")]["maxTokens"] == 1048576
    assert by_pair[("groq", "llama-3.3-70b-versatile")]["maxTokens"] == 131072
    assert ("mistral", "mistral-large-latest") in by_pair


@pytest.mark.asyncio
async def test_custom_declared_model_never_fabricates_price_or_context(db_session, monkeypatch):
    routes = {
        "https://models.dev/api.json": _fake_resp(503, {}),
        "https://openrouter.ai/api/v1/models": _fake_resp(503, {}),
        "https://api.example.com/v1/models": _fake_resp(404, {}),
    }

    async def fake_public(url):
        return url

    monkeypatch.setattr(httpx, "AsyncClient", lambda **k: _FakeAsyncClient(routes))
    monkeypatch.setattr("api.utils.url_guard.assert_public_http_url", fake_public)

    user_id = str(uuid.uuid4())
    ws_id = str(uuid.uuid4())
    await provider_key_service.upsert(
        db_session,
        user_id,
        "custom",
        "sk-astra-test-123456",
        workspace_id=ws_id,
        base_url="https://api.example.com/v1",
        custom_models=["astra-1"],
    )

    payload = await mds.discover_models_payload(
        settings=_empty_settings(), db=db_session, user_id=user_id, workspace_id=ws_id
    )
    astra = next(m for m in payload["models"] if m["id"] == "astra-1")
    assert astra["maxTokens"] is None
    assert astra["costPer1kInput"] is None
    assert astra["pricingKnown"] is False
    assert astra["isFree"] is False
    assert astra["isCustom"] is True


@pytest.mark.asyncio
async def test_invalid_key_reports_real_error_with_zero_fake_fallback(monkeypatch):
    routes = {
        "https://models.dev/api.json": _fake_resp(503, {}),
        "https://openrouter.ai/api/v1/models": _fake_resp(503, {}),
        "https://api.openai.com/v1/models": _fake_resp(401, {}),
    }
    monkeypatch.setattr(httpx, "AsyncClient", lambda **k: _FakeAsyncClient(routes))

    payload = await mds.discover_models_payload(
        settings=_empty_settings(openai_api_key="sk-bad-key")
    )
    assert payload["models"] == []
    assert payload["connectedProviderCount"] == 0
    openai_status = next(p for p in payload["providers"] if p["id"] == "openai")
    assert openai_status["status"] == "error"
    assert "401" in openai_status["error"]


@pytest.mark.asyncio
async def test_discovery_cache_and_invalidation(monkeypatch):
    calls: list[str] = []
    routes = {
        "https://models.dev/api.json": _fake_resp(200, {}),
        "https://openrouter.ai/api/v1/models": _fake_resp(200, {"data": []}),
        "https://api.openai.com/v1/models": _fake_resp(200, {"data": [{"id": "gpt-4o"}]}),
    }
    monkeypatch.setattr(httpx, "AsyncClient", lambda **k: _FakeAsyncClient(routes, calls))
    s = _empty_settings(openai_api_key="sk-cache-test")

    await mds.discover_models_payload(settings=s)
    first_count = sum(1 for u in calls if "api.openai.com" in u)
    assert first_count == 1

    await mds.discover_models_payload(settings=s)
    assert sum(1 for u in calls if "api.openai.com" in u) == 1

    mds.invalidate_model_discovery_cache("openai")
    await mds.discover_models_payload(settings=s)
    assert sum(1 for u in calls if "api.openai.com" in u) == 2
