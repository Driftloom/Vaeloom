"""SP-08b tests: dynamic model catalog, custom BYOK base_url SSRF guards, and reasoning_effort."""

import uuid

import pytest

from api.config import settings
from api.services.llm_service import LLMService
from api.services.model_router import (
    build_model_catalog_payload,
    infer_reasoning_effort_support,
    resolve_reasoning_effort,
)
from api.services.provider_key_service import (
    normalize_custom_models,
    provider_key_service,
    validate_provider_base_url,
)


class TestCustomProviderValidation:
    def test_normalize_custom_models_dedupes_and_trims(self):
        assert normalize_custom_models([" astra-1 ", "", "astra-1", "deepseek/deepseek-r1"]) == [
            "astra-1",
            "deepseek/deepseek-r1",
        ]

    def test_blocks_metadata_host_even_in_local_env(self, monkeypatch):
        monkeypatch.setattr(settings, "service_environment", "local")
        with pytest.raises(ValueError):
            validate_provider_base_url("http://169.254.169.254/latest/meta-data", provider="custom")

    def test_blocks_loopback_and_http_in_production(self, monkeypatch):
        monkeypatch.setattr(settings, "service_environment", "production")
        with pytest.raises(ValueError):
            validate_provider_base_url("http://127.0.0.1:11434/v1", provider="custom")
        with pytest.raises(ValueError):
            validate_provider_base_url("http://api.example.com/v1", provider="custom")

    def test_allows_loopback_in_local_for_custom_and_ollama(self, monkeypatch):
        monkeypatch.setattr(settings, "service_environment", "local")
        assert (
            validate_provider_base_url("http://127.0.0.1:11434/v1/", provider="ollama")
            == "http://127.0.0.1:11434/v1"
        )
        assert (
            validate_provider_base_url("http://localhost:8080/v1", provider="custom")
            == "http://localhost:8080/v1"
        )

    @pytest.mark.asyncio
    async def test_custom_provider_requires_base_url(self, db_session):
        with pytest.raises(ValueError, match="base_url"):
            await provider_key_service.upsert(
                db_session,
                str(uuid.uuid4()),
                "custom",
                "sk-custom-1234567890",
            )


class TestReasoningEffortGating:
    def test_infers_support_accurately(self):
        assert infer_reasoning_effort_support("o3-mini") is True
        assert infer_reasoning_effort_support("claude-3-7-sonnet-20250219") is True
        assert infer_reasoning_effort_support("gemini-2.5-pro") is True
        assert infer_reasoning_effort_support("deepseek/deepseek-r1") is True
        assert infer_reasoning_effort_support("gpt-4o") is False
        assert infer_reasoning_effort_support("gemma4:31b") is False
        assert infer_reasoning_effort_support("claude-3-5-sonnet-20241022") is False

    def test_resolve_reasoning_effort_never_sends_to_unsupported_model(self):
        assert resolve_reasoning_effort("high", task_type="plan_generate", model_id="gpt-4o") is None
        assert resolve_reasoning_effort("auto", task_type="plan_generate", model_id="gemma4:31b") is None

    def test_resolve_reasoning_effort_maps_auto_and_explicit(self):
        assert resolve_reasoning_effort("auto", task_type="intent_classify", model_id="o3-mini") == "low"
        assert resolve_reasoning_effort("auto", task_type="resume_generate", model_id="o3-mini") == "medium"
        assert resolve_reasoning_effort("auto", task_type="plan_generate", model_id="o3-mini") == "high"
        assert resolve_reasoning_effort("low", task_type="plan_generate", model_id="o3-mini") == "low"
        assert resolve_reasoning_effort("bogus", task_type="plan_generate", model_id="o3-mini") is None


class TestDynamicModelCatalogAndRouting:
    @pytest.mark.asyncio
    async def test_custom_model_appears_in_catalog_and_routes_to_custom_endpoint(
        self, db_session, monkeypatch
    ):
        monkeypatch.setattr(settings, "service_environment", "local")
        from api.utils import url_guard

        async def _allow_public(url: str) -> str:
            return url

        monkeypatch.setattr(url_guard, "assert_public_http_url", _allow_public)
        user_id = str(uuid.uuid4())
        ws_id = str(uuid.uuid4())
        await provider_key_service.upsert(
            db_session,
            user_id,
            "custom",
            "sk-astra-secret-123456",
            workspace_id=ws_id,
            base_url="https://api.example.com/v1",
            custom_models=["astra-1", "deepseek/deepseek-r1"],
        )

        payload = await build_model_catalog_payload(
            settings=settings, db=db_session, user_id=user_id, workspace_id=ws_id
        )
        by_id = {m["id"]: m for m in payload["models"]}
        assert "astra-1" in by_id
        assert by_id["astra-1"]["provider"] == "custom"
        assert by_id["astra-1"]["isCustom"] is True
        assert by_id["astra-1"]["status"] == "ready"
        assert by_id["astra-1"]["supportsReasoningEffort"] is False
        assert by_id["deepseek/deepseek-r1"]["supportsReasoningEffort"] is True
        # No OpenAI key configured -> o3-mini must NOT be injected statically
        assert "o3-mini" not in by_id

        route = await LLMService()._resolve_model_byok_route(
            "astra-1", user_id=user_id, workspace_id=ws_id, db=db_session
        )
        assert route is not None
        prov, key, base_url = route
        assert prov == "custom"
        assert key == "sk-astra-secret-123456"
        assert base_url == "https://api.example.com/v1"

    @pytest.mark.asyncio
    async def test_sync_from_db_preserves_display_and_reasoning_metadata(self, db_session):
        from api.models.registries import ModelProviderEntry
        from api.services.model_router import MODEL_CATALOG, ModelRouter

        entry = ModelProviderEntry(
            model_id="o3-mini",
            name="o3-mini",
            provider="openai",
            context_window=200000,
            cost_per_1k_input=0.0011,
            cost_per_1k_output=0.0044,
            tier="powerful",
            health_status="healthy",
            is_active=True,
            capabilities={},
        )
        db_session.add(entry)
        await db_session.flush()

        router = ModelRouter()
        await router.sync_from_db(session=db_session)

        cfg = MODEL_CATALOG["o3-mini"]
        assert cfg.display_name == "OpenAI o3-mini"
        assert cfg.cognitive_role == "byok"
        assert cfg.supports_reasoning_effort is True
        assert cfg.is_platform_managed is False
        assert "reasoning effort" in cfg.description.lower()
