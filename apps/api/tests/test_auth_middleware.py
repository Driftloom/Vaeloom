import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi import Request
from starlette.responses import JSONResponse, Response

import jwt
from api.middleware.auth import AuthMiddleware, PUBLIC_PATHS


def _make_token_request(token_value="Bearer test.token.here"):
    from unittest.mock import MagicMock
    from fastapi import Request
    request = MagicMock(spec=Request)
    request.url.path = "/api/v1/protected"
    request.headers.get.return_value = token_value
    return request


class TestAuthMiddleware:
    @pytest.mark.asyncio
    async def test_public_paths_pass_through(self):
        app = MagicMock()
        middleware = AuthMiddleware(app)
        request = MagicMock(spec=Request)
        request.url.path = "/health"
        call_next = AsyncMock(return_value=Response())
        result = await middleware.dispatch(request, call_next)
        assert result.status_code == 200
        call_next.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_public_paths_set(self):
        assert "/health" in PUBLIC_PATHS
        # Zero-trust: docs/openapi/avatar are NOT public (authenticated).
        # /metrics IS public (Prometheus scrapes credential-less; edge
        # protections still apply) — see auth.py comment.
        assert "/docs" not in PUBLIC_PATHS
        assert "/openapi.json" not in PUBLIC_PATHS
        assert "/metrics" in PUBLIC_PATHS
        assert "/api/v1/auth/login" in PUBLIC_PATHS
        assert "/api/v1/auth/signup" in PUBLIC_PATHS

    @pytest.mark.asyncio
    async def test_missing_auth_header_returns_401(self):
        app = MagicMock()
        middleware = AuthMiddleware(app)
        request = MagicMock(spec=Request)
        request.url.path = "/api/v1/test"
        request.headers.get.return_value = ""
        result = await middleware.dispatch(request, AsyncMock())
        assert isinstance(result, JSONResponse)
        assert result.status_code == 401

    @pytest.mark.asyncio
    async def test_invalid_auth_header_returns_401(self):
        app = MagicMock()
        middleware = AuthMiddleware(app)
        request = MagicMock(spec=Request)
        request.url.path = "/api/v1/test"
        request.headers.get.return_value = "Basic token"
        result = await middleware.dispatch(request, AsyncMock())
        assert isinstance(result, JSONResponse)
        assert result.status_code == 401

    @pytest.mark.asyncio
    async def test_public_auth_path_does_not_check_header(self):
        app = MagicMock()
        middleware = AuthMiddleware(app)
        request = MagicMock(spec=Request)
        request.url.path = "/api/v1/auth/login"
        call_next = AsyncMock(return_value=Response())
        result = await middleware.dispatch(request, call_next)
        assert result.status_code == 200

    @pytest.mark.asyncio
    async def test_expired_token_returns_401(self):
        app = MagicMock()
        middleware = AuthMiddleware(app)
        request = _make_token_request()
        def raise_expired(*a, **kw):
            raise jwt.ExpiredSignatureError()
        with patch("api.middleware.auth.jwt.decode", raise_expired):
            result = await middleware.dispatch(request, AsyncMock())
        assert result.status_code == 401
        assert "Token expired" in result.body.decode()

    @pytest.mark.asyncio
    async def test_invalid_token_returns_401(self):
        app = MagicMock()
        middleware = AuthMiddleware(app)
        request = _make_token_request()
        def raise_invalid(*a, **kw):
            raise jwt.InvalidTokenError()
        with patch("api.middleware.auth.jwt.decode", raise_invalid):
            result = await middleware.dispatch(request, AsyncMock())
        assert result.status_code == 401
        assert "Invalid token" in result.body.decode()


class TestJwksBoundedRefresh:
    def test_unknown_kid_triggers_single_bounded_refresh(self, monkeypatch):
        from api.middleware import auth as auth_mod

        url = "https://example.supabase.co/auth/v1/.well-known/jwks.json"
        auth_mod._jwks_force_refresh_after.clear()

        refreshes = 0
        key = object()

        class FakeJwksClient:
            def get_signing_key_from_jwt(self, _token: str):
                if refreshes == 0:
                    raise jwt.PyJWKClientError('Unable to find a signing key that matches: "kid-new"')
                return key

            def get_signing_keys(self, refresh: bool = False):
                nonlocal refreshes
                assert refresh is True
                refreshes += 1
                return [key]

        client = FakeJwksClient()
        assert auth_mod._get_signing_key_with_bounded_refresh(client, url, "tok") is key
        assert refreshes == 1

        # Second unknown kid inside the cooldown window must NOT force another fetch.
        class StillMissingClient:
            def get_signing_key_from_jwt(self, _token: str):
                raise jwt.PyJWKClientError('Unable to find a signing key that matches: "kid-bad"')

            def get_signing_keys(self, refresh: bool = False):
                nonlocal refreshes
                refreshes += 1
                return []

        with pytest.raises(jwt.PyJWKClientError):
            auth_mod._get_signing_key_with_bounded_refresh(StillMissingClient(), url, "tok")
        assert refreshes == 1

