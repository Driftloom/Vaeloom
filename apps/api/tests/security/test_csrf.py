"""CSRF protection tests — verifies double-submit cookie pattern.

A0.1 narrowed the CSRF challenge to *ambient* credentials. A request that
carries ``Authorization: Bearer …`` or ``X-API-Key`` cannot be forged by a
cross-site page, so it is not challenged — that is what makes the SDK and CLI
writes work at all (both omit the token). A request that authenticates on the
session cookie **can** be forged, so it must present the double-submit token.

Both directions are asserted here, because either one alone is satisfied by a
middleware that does the wrong thing:

* the exemption must not widen to ambient credentials — the cookie direction
  is the one that protects the browser;
* the challenge must not disappear for the browser while the SDK path is
  exempt — that would leave every cookie session CSRF-exposed while the test
  suite stayed green.

The end-to-end proof of "a Bearer request is not CSRF-challenged" is that the
request reaches the route: an exact 201 from a real endpoint, and a 401/422
from credential/body validation — never a 403 from CSRF.
"""

import pytest
from httpx import AsyncClient

from api.services.session_cookies import ACCESS_COOKIE


MUTATED_ENDPOINTS = [
    ("POST", "/api/v1/workspaces"),
    ("POST", "/api/v1/memories"),
    ("POST", "/api/v1/agents"),
    ("POST", "/api/v1/events"),
    ("POST", "/api/v1/search"),
]

SAFE_ENDPOINTS = ["/health", "/health/ready", "/api/v1/auth/login", "/api/v1/auth/signup"]


@pytest.fixture
async def csrf_cookie_client(csrf_client: AsyncClient, monkeypatch) -> AsyncClient:
    """A client authenticated on the session cookie only.

    The cookie is the ambient credential: the browser attaches it to a
    cross-site request whether the page wants it or not. That is the exact
    case the double-submit token defends, so it is the case these tests
    exercise.

    ``X-Auth-Mode: cookie`` is what makes the API hand the tokens over in
    ``Set-Cookie`` instead of the response body. The body-token path is what
    an SDK uses, and it is covered by the Bearer tests below.
    """
    # The Secure attribute would stop httpx from returning the cookie over
    # http://test, which would turn every assertion below into "401" and hide
    # the CSRF decision entirely.
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "0")
    res = await csrf_client.post(
        "/api/v1/auth/signup",
        json={"email": "csrf-cookie@vaeloom.test", "password": "CsrfTest1234!"},
        headers={"X-Auth-Mode": "cookie"},
    )
    assert res.status_code == 201, res.text
    assert ACCESS_COOKIE in csrf_client.cookies, (
        "the cookie-mode signup must set the access cookie, otherwise these "
        "tests would assert on an unauthenticated request"
    )
    return csrf_client


@pytest.mark.asyncio
class TestCSRFProtection:
    """Verify CSRF middleware blocks unauthenticated mutations."""

    @pytest.mark.parametrize("method,path", MUTATED_ENDPOINTS)
    async def test_cookie_mutation_without_csrf_token_blocked(
        self, csrf_cookie_client: AsyncClient, method: str, path: str,
    ):
        """A cookie-authenticated POST/PUT/PATCH/DELETE without CSRF headers must return 403.

        This is the negative control that keeps the A0.1 exemption honest: the
        Bearer exemption must never reach a request that authenticates on the
        cookie.
        """
        res = await csrf_cookie_client.request(method, path)
        assert res.status_code == 403, f"{method} {path} without CSRF should be 403, got {res.status_code}"

    async def test_bearer_write_succeeds_without_csrf_token(
        self, csrf_client: AsyncClient, csrf_auth_headers: dict,
    ):
        """A0.1: an explicit header credential is CSRF-immune.

        The assertion is exact: the write reaches the route and is created.
        A 403 here would mean the exemption regressed; a 422 would mean the
        request never reached the handler.
        """
        res = await csrf_client.post(
            "/api/v1/workspaces",
            headers=csrf_auth_headers,
            json={"name": "Bearer CSRF Workspace"},
        )
        assert res.status_code == 201, res.text

    @pytest.mark.parametrize("method,path", MUTATED_ENDPOINTS)
    async def test_bearer_mutation_is_not_csrf_challenged(
        self, csrf_client: AsyncClient, csrf_auth_headers: dict, method: str, path: str,
    ):
        """No bearer-authenticated mutation is answered by the CSRF wall.

        Without a body these endpoints fail their own validation, so the
        status is 422 — the point is that the failure is the endpoint's, not
        CSRF's.
        """
        res = await csrf_client.request(method, path, headers=csrf_auth_headers)
        assert res.status_code == 422, (
            f"{method} {path} with a bearer credential must reach the route, "
            f"got {res.status_code}: {res.text[:200]}"
        )

    @pytest.mark.parametrize("path", SAFE_ENDPOINTS)
    async def test_safe_endpoint_skips_csrf(self, csrf_client: AsyncClient, path: str):
        """GET and auth endpoints should not require CSRF."""
        res = await csrf_client.get(path)
        assert res.status_code != 403 or res.status_code == 200

    async def test_csrf_token_endpoint_returns_token(self, csrf_client: AsyncClient):
        """GET /csrf-token should return a token and set a cookie."""
        res = await csrf_client.get("/csrf-token")
        assert res.status_code == 200
        body = res.json()
        assert "csrf_token" in body
        assert len(body["csrf_token"]) > 10
        assert "csrf_token" in res.cookies

    async def test_mutation_with_valid_csrf_token_allowed(
        self, csrf_cookie_client: AsyncClient,
    ):
        """POST with matching CSRF header + cookie should pass CSRF check."""
        token_res = await csrf_cookie_client.get("/csrf-token")
        token = token_res.json()["csrf_token"]
        cookie = token_res.cookies.get("csrf_token", "")

        headers = {"X-CSRF-Token": token}
        cookies = {"csrf_token": cookie}

        res = await csrf_cookie_client.post(
            "/api/v1/workspaces",
            headers=headers,
            cookies=cookies,
            json={"name": "CSRF Test Workspace"},
        )
        assert res.status_code != 403, f"Valid CSRF should not return 403, got {res.status_code}"

    async def test_mutation_with_mismatched_csrf_token_blocked(
        self, csrf_cookie_client: AsyncClient,
    ):
        """POST with wrong X-CSRF-Token value should return 403."""
        token_res = await csrf_cookie_client.get("/csrf-token")
        cookie = token_res.cookies.get("csrf_token", "")

        headers = {"X-CSRF-Token": "totally-wrong-token"}
        cookies = {"csrf_token": cookie}

        res = await csrf_cookie_client.post(
            "/api/v1/workspaces",
            headers=headers,
            cookies=cookies,
            json={"name": "Should Fail"},
        )
        assert res.status_code == 403

    async def test_mutation_with_header_only_no_cookie_blocked(
        self, csrf_cookie_client: AsyncClient,
    ):
        """POST with X-CSRF-Token header but no cookie should return 403."""
        token_res = await csrf_cookie_client.get("/csrf-token")
        token = token_res.json()["csrf_token"]

        headers = {"X-CSRF-Token": token}
        # Only the CSRF cookie is removed. The session cookie must survive:
        # dropping it too would make the request unauthenticated, and the
        # 401 that came back would satisfy the assertion for the wrong reason.
        csrf_cookie_client.cookies.delete("csrf_token")

        res = await csrf_cookie_client.post(
            "/api/v1/workspaces",
            headers=headers,
            json={"name": "Should Fail"},
        )
        assert res.status_code == 403

    async def test_mutation_with_cookie_only_no_header_blocked(
        self, csrf_cookie_client: AsyncClient,
    ):
        """POST with cookie but no X-CSRF-Token header should return 403."""
        token_res = await csrf_cookie_client.get("/csrf-token")
        cookie = token_res.cookies.get("csrf_token", "")

        cookies = {"csrf_token": cookie}

        res = await csrf_cookie_client.post(
            "/api/v1/workspaces",
            cookies=cookies,
            json={"name": "Should Fail"},
        )
        assert res.status_code == 403

    async def test_csrf_token_expiry(self):
        """Tokens should expire after TTL."""
        from api.middleware.csrf import CSRFTokenStore
        store = CSRFTokenStore()
        store._ttl = 0.0
        token = store.generate()
        import time
        time.sleep(0.01)
        assert store.validate(token) is False
