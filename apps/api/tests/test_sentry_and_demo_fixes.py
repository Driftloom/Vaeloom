"""Unit tests for conditional Sentry integration and Phase 1 demo fixes."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pytest
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from api.config import settings
from api.infrastructure import sentry as sentry_mod
from api.services.llm_service import LLMProviderError, LLMService


class TestSentryIntegration:
    def test_setup_sentry_disabled_when_dsn_empty(self, monkeypatch):
        monkeypatch.setattr(settings, "sentry_dsn", "")
        mock_init = MagicMock()
        monkeypatch.setattr("sentry_sdk.init", mock_init)

        assert sentry_mod.setup_sentry() is False
        mock_init.assert_not_called()

    def test_setup_sentry_enables_privacy_safe_defaults(self, monkeypatch):
        from sentry_sdk.client import _get_options

        monkeypatch.setattr(settings, "sentry_dsn", "https://public@example.ingest.sentry.io/123")
        monkeypatch.setattr(settings, "sentry_traces_sample_rate", 0.0)
        captured: dict = {}

        def fake_init(**kwargs):
            captured.update(kwargs)

        monkeypatch.setattr("sentry_sdk.init", fake_init)

        assert sentry_mod.setup_sentry() is True
        # Validate every option against installed sentry-sdk 3.x ClientConstructor.
        validated = _get_options(**captured)
        assert validated["dsn"] == "https://public@example.ingest.sentry.io/123"
        assert validated["data_collection"]["user_info"] is False
        assert validated["data_collection"]["cookies"] == {"mode": "off"}
        assert validated["data_collection"]["http_bodies"] == []
        assert validated["data_collection"]["gen_ai"] == {"inputs": False, "outputs": False}
        assert validated["traces_sample_rate"] == 0.0
        assert validated["before_send"] is sentry_mod.before_send

    def test_setup_sentry_invalid_dsn_fails_open(self, monkeypatch):
        """A placeholder/malformed DSN must disable telemetry, not break import."""
        from sentry_sdk.utils import BadDsn

        monkeypatch.setattr(
            settings, "sentry_dsn", "https://your-key@sentry.io/your-project-id"
        )

        def boom(**_kwargs):
            raise BadDsn("Invalid project in DSN ('your-project-id')")

        monkeypatch.setattr("sentry_sdk.init", boom)

        assert sentry_mod.setup_sentry() is False

    @pytest.mark.parametrize(
        "exc",
        [
            StarletteHTTPException(status_code=401, detail="Not authenticated"),
            StarletteHTTPException(status_code=403, detail="Forbidden"),
            StarletteHTTPException(status_code=404, detail="Not found"),
            StarletteHTTPException(status_code=429, detail="Rate limited"),
            RequestValidationError([]),
            LLMProviderError("No key configured"),
        ],
    )
    def test_before_send_drops_expected_client_and_provider_errors(self, exc):
        hint = {"exc_info": (type(exc), exc, None)}
        assert sentry_mod.before_send({"message": "noise"}, hint) is None

    def test_before_send_scrubs_secrets_and_pii_on_500(self):
        exc = RuntimeError("unexpected failure")
        hint = {"exc_info": (type(exc), exc, None)}
        event = {
            "request": {
                "headers": {
                    "Authorization": "Bearer secret-jwt",
                    "Cookie": "vaeloom_at=abc",
                    "X-CSRF-Token": "csrf-123",
                    "X-Request-ID": "req-1",
                },
                "cookies": {"vaeloom_at": "abc"},
                "data": {"password": "pw", "api_key": "sk-live-123", "title": "safe"},
            },
            "user": {
                "id": "user-123",
                "email": "demo@vaeloom.app",
                "username": "demo",
                "ip_address": "127.0.0.1",
            },
            "extra": {"access_token": "tok", "workspace_id": "ws-1"},
        }

        cleaned = sentry_mod.before_send(event, hint)
        assert cleaned is not None
        assert cleaned["request"]["headers"]["Authorization"] == "[Filtered]"
        assert cleaned["request"]["headers"]["Cookie"] == "[Filtered]"
        assert cleaned["request"]["headers"]["X-CSRF-Token"] == "[Filtered]"
        assert cleaned["request"]["headers"]["X-Request-ID"] == "req-1"
        assert cleaned["request"]["cookies"] == "[Filtered]"
        assert cleaned["request"]["data"] == {
            "password": "[Filtered]",
            "api_key": "[Filtered]",
            "title": "safe",
        }
        assert cleaned["user"] == {"id": "user-123"}
        assert cleaned["extra"] == {"access_token": "[Filtered]", "workspace_id": "ws-1"}


class TestLlmMockKeyFailClosed:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_key", ["mock-key", "test-key"])
    async def test_resolve_api_key_rejects_synthetic_keys_outside_tests(self, monkeypatch, bad_key):
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        monkeypatch.setattr(settings, "service_environment", "local")
        monkeypatch.setattr(settings, "llm_provider", "groq")
        monkeypatch.setattr(settings, "llm_api_key", bad_key)

        svc = LLMService()
        with pytest.raises(ValueError, match="refusing to call provider"):
            await svc._resolve_api_key("groq")


class TestDemoSeedOnboardingCleanup:
    @pytest.mark.asyncio
    async def test_ensure_identity_removes_onboarding_state(self, db_session):
        from sqlalchemy import select

        import scripts.seed as seed_mod
        from api.models.schema import OnboardingState

        user_id, workspace_id, _tenant_id = await seed_mod._ensure_identity(db_session)
        # Seed a stale OnboardingState row and re-run _ensure_identity.
        db_session.add(
            OnboardingState(
                id=uuid.uuid4(),
                user_id=user_id,
                workspace_id=workspace_id,
                current_step="PROFILE",
                is_completed=False,
            )
        )
        await db_session.flush()

        await seed_mod._ensure_identity(db_session)
        remaining = (
            await db_session.execute(
                select(OnboardingState).where(OnboardingState.user_id == user_id)
            )
        ).scalars().all()
        assert remaining == []
