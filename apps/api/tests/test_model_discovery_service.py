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
    from urllib.parse import urlparse

    first_count = sum(1 for u in calls if urlparse(u).hostname == "api.openai.com")
    assert first_count == 1

    await mds.discover_models_payload(settings=s)
    assert sum(1 for u in calls if urlparse(u).hostname == "api.openai.com") == 1

    mds.invalidate_model_discovery_cache("openai")
    await mds.discover_models_payload(settings=s)
    assert sum(1 for u in calls if urlparse(u).hostname == "api.openai.com") == 2


def test_pricing_requires_explicit_zero_for_free_and_preserves_dynamic_sentinel():
    or_dyn = mds._index_openrouter_entry({"id": "openrouter/auto", "pricing": {"prompt": "0", "completion": "-1"}})
    assert or_dyn["is_free"] is False
    assert or_dyn["cost_per_1k_output"] is None
    assert or_dyn["pricing_present"] is True

    # Stale cached metadata must not overwrite explicit dynamic/unknown "-1" pricing.
    stale_meta = {
        "openrouter:openrouter/auto": {
            "cost_per_1k_input": 0.001,
            "cost_per_1k_output": 0.002,
            "pricing_known": True,
            "is_free": False,
        }
    }
    enriched = mds._enrich_model("openrouter", {"id": "openrouter/auto", **or_dyn}, stale_meta)
    assert enriched["costPer1kInput"] is not None
    assert enriched["costPer1kOutput"] is None
    assert enriched["isFree"] is False

    or_both_neg = mds._index_openrouter_entry({"id": "openrouter/dyn", "pricing": {"prompt": "-1", "completion": "-1"}})
    enriched_neg = mds._enrich_model("openrouter", {"id": "openrouter/dyn", **or_both_neg}, stale_meta)
    assert enriched_neg["pricingKnown"] is False
    assert enriched_neg["costPer1kInput"] is None
    assert enriched_neg["isFree"] is False

    md_idx = mds._index_models_dev_payload(
        {"p": {"models": {"m-zero-only-in": {"id": "m-zero-only-in", "cost": {"input": 0}}}}}
    )
    assert md_idx["p:m-zero-only-in"]["is_free"] is False


def test_mistral_and_ollama_chat_filters():
    assert mds._is_chat_capable("mistral", "mistral-embed", {"capabilities": {"completion_chat": False}}) is False
    assert mds._is_chat_capable("mistral", "mistral-small-latest", {"capabilities": {"completion_chat": True}}) is True
    assert mds._is_chat_capable("ollama", "nomic-embed-text-embedding", {}) is False
    assert mds._is_chat_capable("ollama", "llama3.2", {}) is True


def test_ollama_uses_provider_scoped_llm_api_key_fallback():
    creds = mds._resolve_platform_credentials(
        _empty_settings(llm_provider="ollama", llm_api_key="ol-scoped-key", ollama_base_url="https://ollama.com")
    )
    assert "ollama" in creds
    assert creds["ollama"]["api_key"] == "ol-scoped-key"


@pytest.mark.asyncio
async def test_failed_metadata_refresh_retains_previous_index(monkeypatch):
    mds._metadata_cache = None
    mds._metadata_sources["models_dev"] = {}
    mds._metadata_sources["openrouter"] = {}

    ok_routes = {
        "https://models.dev/api.json": _fake_resp(
            200, {"openai": {"models": {"gpt-4o": {"id": "gpt-4o", "limit": {"context": 128000}}}}}
        ),
        "https://openrouter.ai/api/v1/models": _fake_resp(200, {"data": []}),
    }
    monkeypatch.setattr(httpx, "AsyncClient", lambda **k: _FakeAsyncClient(ok_routes))
    first = await mds._load_metadata_index(force=True)
    assert "openai:gpt-4o" in first

    fail_routes = {
        "https://models.dev/api.json": _fake_resp(503, {}),
        "https://openrouter.ai/api/v1/models": _fake_resp(503, {}),
    }
    monkeypatch.setattr(httpx, "AsyncClient", lambda **k: _FakeAsyncClient(fail_routes))
    after_fail = await mds._load_metadata_index(force=True)
    assert "openai:gpt-4o" in after_fail
    assert mds._metadata_cache is not None
    assert mds._metadata_cache[1] == mds._METADATA_CACHE_TTL_ERR_S


@pytest.mark.live_provider
@pytest.mark.asyncio
async def test_openrouter_only_user_provider_override_routes_to_openrouter(monkeypatch):
    from api.services.llm_service import LLMService

    svc = LLMService()
    seen: list[tuple[str, str]] = []

    async def _fake_resolve(self, provider, user_id=None, workspace_id=None, db=None, explicit_key=None):
        seen.append(("resolve", provider))
        return ("openrouter", "sk-or-only") if provider == "openrouter" else (provider, "")

    async def _fake_openai(self, messages, model, temperature, max_tokens, api_key=None, provider="openai", **kwargs):
        seen.append(("call", f"{provider}:{model}:{api_key}"))
        return {"content": "ok", "model": model, "usage": {}}

    monkeypatch.setattr(LLMService, "_resolve_api_key", _fake_resolve)
    monkeypatch.setattr(LLMService, "_openai_completion", _fake_openai)

    out = await svc.generate_completion(
        [{"role": "user", "content": "hi"}],
        model="google/gemini-2.5-flash",
        provider_override="openrouter",
    )
    assert out["content"] == "ok"
    assert ("call", "openrouter:google/gemini-2.5-flash:sk-or-only") in seen


def test_ollama_endpoint_does_not_duplicate_v1_suffix():
    from api.services.llm_service import _resolve_openai_compat_endpoint

    url_with_v1, _, _ = _resolve_openai_compat_endpoint("ollama", "k", "https://ollama.example.com/v1")
    url_without_v1, _, _ = _resolve_openai_compat_endpoint("ollama", "k", "https://ollama.example.com")
    assert url_with_v1 == "https://ollama.example.com/v1/chat/completions"
    assert url_without_v1 == "https://ollama.example.com/v1/chat/completions"


@pytest.mark.live_provider
@pytest.mark.asyncio
async def test_stream_refuses_mismatched_key_for_custom_endpoint(monkeypatch):
    from api.services.llm_service import LLMProviderError, LLMService

    svc = LLMService()

    async def _fake_route(self, model, **kwargs):
        return None, None, None

    async def _fake_base(self, provider, **kwargs):
        return "https://custom.example.com/v1"

    async def _fake_resolve(self, provider, **kwargs):
        return "openai", "sk-platform-leak"

    monkeypatch.setattr(LLMService, "_resolve_model_byok_route", _fake_route)
    monkeypatch.setattr(LLMService, "_resolve_provider_base_url", _fake_base)
    monkeypatch.setattr(LLMService, "_resolve_api_key", _fake_resolve)

    with pytest.raises(LLMProviderError):
        async for _ in svc.generate_completion_stream(
            [{"role": "user", "content": "hi"}],
            model="custom-model",
            provider_override="custom",
        ):
            pass


@pytest.mark.live_provider
@pytest.mark.asyncio
async def test_custom_base_url_ssrf_guard_blocks_private_host(monkeypatch):
    from api.config import settings
    from api.services.llm_service import LLMProviderError, LLMService
    from api.utils import url_guard

    svc = LLMService()
    monkeypatch.setattr(settings, "service_environment", "production")

    async def _blocked(url):
        raise url_guard.UrlBlockedError("private IP blocked")

    monkeypatch.setattr(url_guard, "assert_public_http_url", _blocked)
    with pytest.raises(LLMProviderError, match="Blocked custom base_url"):
        await svc._assert_custom_destination("https://internal.example.com/v1", "custom")
