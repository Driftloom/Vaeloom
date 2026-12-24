"""The one product error envelope (A0.2 / §36.8).

Contract: every 4xx/5xx carries a string ``error.code``, a non-empty
``request_id`` equal to the ``X-Request-ID`` header, a ``docs_url``, and the
legacy top-level ``detail``. SCIM is covered separately by RFC 7644 tests.
"""
import pytest
from httpx import AsyncClient

from api.errors import ApiError, ERROR_REGISTRY
from api.middleware.exception_handler import problem_envelope


class TestProblemEnvelope:
    def test_contract_fields(self):
        body = problem_envelope(403, "Forbidden", None, None)
        assert body["success"] is False
        assert body["error"]["code"] == "forbidden"
        assert isinstance(body["error"]["code"], str)
        assert body["error"]["message"] == "Forbidden"
        assert body["error"]["details"] is None
        assert body["error"]["request_id"]
        assert body["error"]["docs_url"] == "https://docs.vaeloom.dev/errors/forbidden"
        assert body["type"] == "https://api.vaeloom.app/errors/forbidden"
        assert body["title"] == "Forbidden"
        assert body["status"] == 403
        assert "instance" not in body

    def test_unknown_status_falls_back(self):
        body = problem_envelope(418, "teapot", None, None)
        assert body["error"]["code"] == "bad_request"
        assert body["type"] == "https://api.vaeloom.app/errors/bad-request"
        assert body["status"] == 418

    def test_explicit_code_and_details(self):
        body = problem_envelope(
            403,
            "Upgrade required",
            {"feature": "sso"},
            None,
            code="upgrade_required",
        )
        assert body["error"]["code"] == "upgrade_required"
        assert body["error"]["details"] == {"feature": "sso"}
        assert body["error"]["docs_url"].endswith("/upgrade_required")
        assert body["title"] == "Plan upgrade required"

    def test_api_error_carries_registered_code(self):
        exc = ApiError("tenant_suspended", "Suspended", {"tenant_id": "t1"})
        assert exc.status_code == 403
        assert exc.code == "tenant_suspended"
        assert exc.details == {"tenant_id": "t1"}

    def test_registry_codes_are_snake_case_and_unique_by_status_default(self):
        assert ERROR_REGISTRY
        for code in ERROR_REGISTRY:
            assert code == code.lower()
            assert " " not in code and "-" not in code


class TestLiveErrorShapes:
    pytestmark = pytest.mark.asyncio

    async def test_401_has_contract_fields(self, client: AsyncClient):
        res = await client.get("/api/v1/memories")
        assert res.status_code == 401
        assert res.headers["content-type"].startswith("application/problem+json")
        body = res.json()
        assert body["error"]["code"] == "unauthorized"
        assert body["error"]["request_id"] == res.headers["X-Request-ID"]
        assert body["error"]["docs_url"] == "https://docs.vaeloom.dev/errors/unauthorized"
        assert body["type"] == "https://api.vaeloom.app/errors/unauthorized"
        assert body["title"] == "Unauthorized"
        assert body["status"] == 401
        assert body["instance"] == "/api/v1/memories"
        assert body["detail"] == "Not authenticated"

    async def test_404_has_contract_fields(self, client: AsyncClient):
        res = await client.post("/api/v1/auth/signup", json={
            "email": "envelope@test.com", "password": "Test1234!",
        })
        token = res.json()["access_token"]
        res = await client.get("/api/v1/no-such-route-xyz",
                               headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 404
        body = res.json()
        assert body["error"]["code"] == "not_found"
        assert body["error"]["request_id"] == res.headers["X-Request-ID"]
        assert body["type"] == "https://api.vaeloom.app/errors/not-found"
        assert body["status"] == 404

    async def test_422_keeps_detail_array_and_field_details(self, client: AsyncClient):
        res = await client.post("/api/v1/auth/signup", json={"email": "not-an-email"})
        assert res.status_code == 422
        assert res.headers["content-type"].startswith("application/problem+json")
        body = res.json()
        assert body["error"]["code"] == "validation_error"
        assert body["error"]["request_id"] == res.headers["X-Request-ID"]
        assert body["type"] == "https://api.vaeloom.app/errors/validation-error"
        assert isinstance(body["detail"], list) and len(body["detail"]) > 0
        assert isinstance(body["error"]["details"]["fields"], list)
        assert body["success"] is False
