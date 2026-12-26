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
        assert validated["data_collection"]["stack_frame_variables"] is False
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

    def test_before_send_scrubs_url_query_tags_and_breadcrumbs(self):
        exc = RuntimeError("unexpected failure")
        hint = {"exc_info": (type(exc), exc, None)}
        event = {
            "request": {
                "url": "https://api.vaeloom.app/workspaces/ws-1/invitations/abc?token=secret-token",
                "query_string": "token=secret-token",
            },
            "tags": {
                "correlation_id": "corr-1",
                "access_token": "tok-secret",
                "path": "/workspaces/{workspace_id}/invitations/{token}/accept",
            },
            "breadcrumbs": {
                "values": [
                    {
                        "category": "http",
                        "message": "GET https://api.vaeloom.app/reset?token=secret-reset",
                        "url": "https://api.vaeloom.app/reset?token=secret-reset#frag",
                        "data": {
                            "Authorization": "Bearer secret",
                            "route": "/workspaces",
                            "href": "https://api.vaeloom.app/invite?token=secret-invite",
                        },
                    }
                ]
            },
        }

        cleaned = sentry_mod.before_send(event, hint)
        assert cleaned is not None
        assert cleaned["request"]["url"] == (
            "https://api.vaeloom.app/workspaces/ws-1/invitations/[Filtered]"
        )
        assert cleaned["request"]["query_string"] == "[Filtered]"
        assert cleaned["tags"] == {
            "correlation_id": "corr-1",
            "access_token": "[Filtered]",
            "path": "/workspaces/{workspace_id}/invitations/{token}/accept",
        }
        crumb = cleaned["breadcrumbs"]["values"][0]
        assert crumb["message"] == "GET https://api.vaeloom.app/reset"
        assert crumb["url"] == "https://api.vaeloom.app/reset"
        assert crumb["data"] == {
            "Authorization": "[Filtered]",
            "route": "/workspaces",
            "href": "https://api.vaeloom.app/invite",
        }

    def test_before_send_scrubs_nested_url_values_in_tags_and_breadcrumb_data(self):
        exc = RuntimeError("unexpected failure")
        hint = {"exc_info": (type(exc), exc, None)}
        event = {
            "tags": {
                "url": "https://api.vaeloom.app/invitations/tag-secret/accept?token=tag-query",
                "nested": {
                    "href": "/invitations/nested-tag-secret/decline?token=nested-query"
                },
                "links": [
                    "https://api.vaeloom.app/verification/list-tag-secret?token=list-query"
                ],
            },
            "breadcrumbs": {
                "values": [
                    {
                        "message": "request failed",
                        "data": {
                            "request": {
                                "href": "https://api.vaeloom.app/invitations/data-secret/accept?token=data-query",
                                "headers": {"Authorization": "Bearer data-secret-header"},
                            },
                            "links": [
                                "https://api.vaeloom.app/invitations/list-secret/accepted#frag",
                                {"uri": "/reset/object-secret?token=object-query"},
                            ],
                        },
                    }
                ]
            },
            "extra": {
                "context": {
                    "url": "https://api.vaeloom.app/invitations/extra-secret/accept?token=extra-query"
                }
            },
        }

        cleaned = sentry_mod.before_send(event, hint)
        assert cleaned is not None
        rendered = repr(cleaned)
        for secret in (
            "tag-secret",
            "tag-query",
            "nested-tag-secret",
            "nested-query",
            "list-tag-secret",
            "list-query",
            "data-secret",
            "data-query",
            "data-secret-header",
            "list-secret",
            "object-secret",
            "object-query",
            "extra-secret",
            "extra-query",
        ):
            assert secret not in rendered
        assert cleaned["tags"]["url"] == (
            "https://api.vaeloom.app/invitations/[Filtered]/accept"
        )
        assert cleaned["tags"]["nested"]["href"] == (
            "/invitations/[Filtered]/decline"
        )
        assert cleaned["tags"]["links"] == [
            "https://api.vaeloom.app/verification/[Filtered]"
        ]
        data = cleaned["breadcrumbs"]["values"][0]["data"]
        assert data["request"]["href"] == (
            "https://api.vaeloom.app/invitations/[Filtered]/accept"
        )
        assert data["request"]["headers"]["Authorization"] == "[Filtered]"
        assert data["links"] == [
            "https://api.vaeloom.app/invitations/[Filtered]/accepted",
            {"uri": "/reset/[Filtered]"},
        ]
        assert cleaned["extra"]["context"]["url"] == (
            "https://api.vaeloom.app/invitations/[Filtered]/accept"
        )

    def test_before_send_scrubs_list_valued_request_data_and_env(self):
        exc = RuntimeError("unexpected failure")
        hint = {"exc_info": (type(exc), exc, None)}
        event = {
            "request": {
                "data": [
                    {"password": "pw-list-secret", "title": "safe"},
                    "https://api.vaeloom.app/reset?token=list-data-token",
                ],
                "env": {"OPENAI_API_KEY": "sk-env-secret", "PATH": "/usr/bin"},
            }
        }

        cleaned = sentry_mod.before_send(event, hint)
        assert cleaned is not None
        assert cleaned["request"]["data"][0] == {
            "password": "[Filtered]",
            "title": "safe",
        }
        assert "list-data-token" not in cleaned["request"]["data"][1]
        assert cleaned["request"]["env"] == {
            "OPENAI_API_KEY": "[Filtered]",
            "PATH": "/usr/bin",
        }
        assert "pw-list-secret" not in repr(cleaned)

    def test_before_send_redacts_containers_beyond_depth_budget(self):
        exc = RuntimeError("unexpected failure")
        hint = {"exc_info": (type(exc), exc, None)}
        nested: dict = {"password": "deep-depth-secret"}
        for _ in range(5):
            nested = {"nested": nested}
        event = {"extra": nested}

        cleaned = sentry_mod.before_send(event, hint)
        assert cleaned is not None
        assert "deep-depth-secret" not in repr(cleaned)
        assert "[Filtered]" in repr(cleaned["extra"])

    @pytest.mark.asyncio
    async def test_failing_invitation_event_omits_token_from_url_and_breadcrumbs(
        self, monkeypatch, caplog
    ):
        import logging

        from starlette.requests import Request

        from api.middleware import exception_handler as eh

        token = "invitation-bearer-secret-123"
        captured: dict = {}

        def fake_capture(exc: BaseException, **tags: str | None) -> str:
            captured["tags"] = tags
            return "event-1"

        monkeypatch.setattr(eh, "capture_exception_if_enabled", fake_capture)
        scope = {
            "type": "http",
            "method": "POST",
            "path": f"/api/v1/workspaces/ws-1/invitations/{token}/accept",
            "query_string": b"token=query-secret",
            "headers": [],
            "route": type(
                "Route",
                (),
                {"path": "/api/v1/workspaces/{workspace_id}/invitations/{token}/accept"},
            )(),
        }
        request = Request(scope)
        with caplog.at_level(logging.ERROR):
            response = await eh.generic_exception_handler(request, RuntimeError("boom"))

        assert response.status_code == 500
        handler_records = [
            record
            for record in caplog.records
            if "Unhandled exception" in record.getMessage()
        ]
        assert len(handler_records) == 1
        message = handler_records[0].getMessage()
        assert token not in message
        assert "path=/api/v1/workspaces/{workspace_id}/invitations/{token}/accept" in message
        assert captured["tags"]["path"] == (
            "/api/v1/workspaces/{workspace_id}/invitations/{token}/accept"
        )
        assert token not in repr(captured["tags"])

        exc = RuntimeError("boom")
        event = {
            "request": {
                "url": f"https://api.vaeloom.app{scope['path']}?token=query-secret",
                "method": "POST",
            },
            "tags": {**captured["tags"], "method": "POST"},
            "breadcrumbs": {
                "values": [
                    {
                        "category": "log",
                        "level": "error",
                        "message": message,
                    }
                ]
            },
        }
        cleaned = sentry_mod.before_send(event, {"exc_info": (RuntimeError, exc, None)})
        assert cleaned is not None
        assert cleaned["request"]["method"] == "POST"
        assert cleaned["request"]["url"] == (
            "https://api.vaeloom.app/api/v1/workspaces/ws-1/invitations/[Filtered]/accept"
        )
        assert cleaned["tags"]["path"] == (
            "/api/v1/workspaces/{workspace_id}/invitations/{token}/accept"
        )
        assert cleaned["tags"]["correlation_id"]
        assert token not in cleaned["request"]["url"]
        assert all(token not in crumb["message"] for crumb in cleaned["breadcrumbs"]["values"])

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("/api/v1/workspaces/invitations/secret-invite/accept", "/api/v1/workspaces/invitations/[Filtered]/accept"),
            ("/reset/reset-secret-value", "/reset/[Filtered]"),
            ("/api/v1/verification/opaque-token-32chars-0123456789ab/confirm", "/api/v1/verification/[Filtered]/confirm"),
            ("/api/v1/workspaces/ws-1/invitations/{token}/accept", "/api/v1/workspaces/ws-1/invitations/{token}/accept"),
            ("/test-route", "/test-route"),
        ],
    )
    def test_redact_secret_path_segments(self, path, expected):
        from api.utils.path_redaction import redact_secret_path_segments

        assert redact_secret_path_segments(path) == expected

    def test_safe_request_path_prefers_template_and_redacts_missing_route(self):
        from types import SimpleNamespace

        from api.utils.path_redaction import safe_request_path

        routed = SimpleNamespace(
            scope={"route": SimpleNamespace(path="/api/v1/invitations/{token}/accept")},
            url=SimpleNamespace(path="/api/v1/invitations/secret-token-123/accept"),
        )
        assert safe_request_path(routed) == "/api/v1/invitations/{token}/accept"

        unrouted = SimpleNamespace(
            scope={},
            url=SimpleNamespace(path="/api/v1/invitations/secret-token-123/accept"),
        )
        assert safe_request_path(unrouted) == "/api/v1/invitations/[Filtered]/accept"

    @pytest.mark.asyncio
    async def test_captured_auth_login_db_failure_omits_password_from_stack_frames(
        self, monkeypatch
    ):
        from unittest.mock import AsyncMock

        from sentry_sdk.client import _get_options
        from sentry_sdk.utils import serialize_frame

        from api.services.auth_service import AuthService

        monkeypatch.setattr(settings, "sentry_dsn", "https://public@example.ingest.sentry.io/123")
        monkeypatch.setattr(settings, "sentry_traces_sample_rate", 0.0)
        captured: dict = {}
        monkeypatch.setattr("sentry_sdk.init", lambda **kwargs: captured.update(kwargs))

        assert sentry_mod.setup_sentry() is True
        validated = _get_options(**captured)
        assert validated["data_collection"]["stack_frame_variables"] is False

        class FakeClient:
            options = validated

        monkeypatch.setattr("sentry_sdk.get_client", lambda: FakeClient())

        db = MagicMock()
        db.execute = AsyncMock(side_effect=RuntimeError("db down"))
        password = "SuperSecret-Password-123!"

        with pytest.raises(RuntimeError, match="db down") as exc_info:
            await AuthService().login("demo@vaeloom.app", password, db=db)

        frames = []
        tb = exc_info.value.__traceback__
        while tb is not None:
            frames.append(serialize_frame(tb.tb_frame))
            tb = tb.tb_next

        assert frames
        assert all("vars" not in frame for frame in frames)
        assert password not in repr(frames)

    @pytest.mark.asyncio
    async def test_generic_exception_handler_tags_route_template_not_secret_path(self, monkeypatch):
        from types import SimpleNamespace

        from starlette.requests import Request

        from api.middleware import exception_handler as eh

        captured: dict = {}

        def fake_capture(exc: BaseException, **tags: str | None) -> None:
            captured["tags"] = tags
            return None

        monkeypatch.setattr(eh, "capture_exception_if_enabled", fake_capture)
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/workspaces/ws-1/invitations/super-secret-token/accept",
            "query_string": b"token=query-secret",
            "headers": [],
            "route": SimpleNamespace(
                path="/api/v1/workspaces/{workspace_id}/invitations/{token}/accept"
            ),
        }
        response = await eh.generic_exception_handler(Request(scope), RuntimeError("boom"))

        assert response.status_code == 500
        assert captured["tags"]["path"] == (
            "/api/v1/workspaces/{workspace_id}/invitations/{token}/accept"
        )
        assert "super-secret-token" not in repr(captured["tags"])
        assert "query-secret" not in repr(captured["tags"])

    @pytest.mark.asyncio
    async def test_generic_exception_handler_omits_path_when_no_route_matched(self, monkeypatch):
        from starlette.requests import Request

        from api.middleware import exception_handler as eh

        captured: dict = {}

        def fake_capture(exc: BaseException, **tags: str | None) -> None:
            captured["tags"] = tags
            return None

        monkeypatch.setattr(eh, "capture_exception_if_enabled", fake_capture)
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/invitations/super-secret-token/accept",
            "query_string": b"",
            "headers": [],
        }
        response = await eh.generic_exception_handler(Request(scope), RuntimeError("boom"))

        assert response.status_code == 500
        assert "path" not in captured["tags"]
        assert "super-secret-token" not in repr(captured["tags"])


class TestLlmMockKeyFailClosed:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_key", ["mock-key", "test-key"])
    async def test_resolve_api_key_rejects_synthetic_keys_outside_tests(self, monkeypatch, bad_key):
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        monkeypatch.setattr(settings, "service_environment", "local")
        monkeypatch.setattr(settings, "llm_provider", "groq")
        monkeypatch.setattr(settings, "llm_api_key", bad_key)

        svc = LLMService()
        with pytest.raises(LLMProviderError, match="refusing to call provider"):
            await svc._resolve_api_key("groq")

    @pytest.mark.asyncio
    async def test_resolve_api_key_rejects_synthetic_explicit_override(self, monkeypatch):
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        monkeypatch.setattr(settings, "service_environment", "local")
        monkeypatch.setattr(settings, "llm_provider", "groq")

        svc = LLMService()
        with pytest.raises(LLMProviderError, match="refusing to call provider"):
            await svc._resolve_api_key("groq", explicit_key="test-override-key")

    @pytest.mark.asyncio
    async def test_resolve_api_key_rejects_synthetic_system_fallback_from_byok(self, monkeypatch):
        from unittest.mock import AsyncMock

        from api.services import provider_key_service as pks

        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        monkeypatch.setattr(settings, "service_environment", "local")
        monkeypatch.setattr(settings, "llm_provider", "groq")
        monkeypatch.setattr(
            pks.provider_key_service,
            "resolve_effective",
            AsyncMock(
                return_value={
                    "source": "system",
                    "row": None,
                    "key": "mock-key",
                    "hint": None,
                    "is_valid": None,
                    "last_validated_at": None,
                }
            ),
        )

        svc = LLMService()
        with pytest.raises(LLMProviderError, match="refusing to call provider"):
            await svc._resolve_api_key("groq", user_id="user-1", db=MagicMock())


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
