"""A7 — public-endpoint allowlists agree, and each public endpoint has a posture.

The auth allowlist (``middleware/auth.py``) decides who may call an endpoint
without credentials. The CSRF allowlist (``middleware/csrf.py``) decides which
mutating endpoints are exempt from the double-submit token. Two lists that
drift apart are how a public endpoint ends up half-protected, so the contract
is pinned here:

* every public endpoint that accepts a mutating method has an **explicit**
  CSRF posture — skipped, challenged, or conditional;
* a CSRF skip never exempts an endpoint that still depends on cookie auth;
* the CSRF middleware's actual decision matches the declared posture;
* the wrong HTTP method is rejected;
* an endpoint that is public for *auth* purposes but still needs a credential
  (the SCIM token mint) is not open.

The posture table is the contract. When a public endpoint is added or its
posture changes, this file has to change with it — that is the point.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from starlette.requests import Request
from starlette.responses import JSONResponse

from api.middleware.auth import PUBLIC_PATHS, PUBLIC_PREFIXES, PUBLIC_PREFIX_EXCEPTIONS
from api.middleware.csrf import (
    MUTATING_METHODS as CSRF_MUTATING_METHODS,
)
from api.middleware.csrf import (
    REFRESH_PATH,
    SKIP_PATHS,
    SKIP_PREFIXES,
    SKIP_PREFIX_EXCEPTIONS,
    CSRFMiddleware,
)

#: CSRF posture of every public endpoint that accepts a mutating method.
#:
#: ``skip``       — no double-submit token required.
#: ``challenge``  — the token is required (the browser client sends it).
#: ``conditional``— decided by the credential (refresh only).
PUBLIC_MUTATING_POSTURE: dict[str, str] = {
    "/api/v1/auth/signup": "skip",
    "/api/v1/auth/login": "skip",
    "/api/v1/auth/forgot-password": "skip",
    "/api/v1/auth/reset-password": "skip",
    # IdP form POST: protected by the one-time request id, not by a token.
    "/api/v1/auth/saml/callback": "skip",
    # Body credential only; a cookie-borne refresh is challenged.
    "/api/v1/auth/refresh": "conditional",
    # Credential-bearing, pre-auth endpoints: the browser attaches the token.
    "/api/v1/auth/mfa/verify": "challenge",
    "/api/v1/auth/verify-email": "challenge",
    "/api/v1/auth/resend-verification": "challenge",
    # Explicit provider token in the body: not ambient, so not forgeable.
    "/api/v1/auth/sso/{provider}": "skip",
    # Provider-signed webhook.
    "/api/v1/gmail/webhook": "skip",
}


def _app_routes(client: AsyncClient) -> dict[str, set[str]]:
    """Path → methods, from the running test app.

    FastAPI wraps every ``include_router`` in a lazy ``_IncludedRouter`` that
    keeps the children on ``original_router`` and the prefix on
    ``include_context.prefix``, so the traversal follows that structure rather
    than reading ``app.routes`` directly.
    """
    app = client._transport.app
    routes: dict[str, set[str]] = {}

    def walk(routes_iter, prefix: str) -> None:
        for route in routes_iter:
            include_ctx = getattr(route, "include_context", None)
            child_prefix = prefix
            if include_ctx is not None:
                child_prefix = prefix + (getattr(include_ctx, "prefix", "") or "")
            original = getattr(route, "original_router", None)
            if original is not None:
                walk(original.routes, child_prefix)
                continue
            children = getattr(route, "routes", None)
            if children:
                walk(children, child_prefix)
                continue
            path = getattr(route, "path", None)
            methods = getattr(route, "methods", None)
            if not path or not methods:
                continue
            routes.setdefault(child_prefix + path, set()).update(
                m for m in methods if m not in {"HEAD", "OPTIONS"}
            )

    walk(app.routes, "")
    return routes


def _is_public(path: str) -> bool:
    if path in PUBLIC_PATHS:
        return True
    for prefix in PUBLIC_PREFIXES:
        if path.startswith(prefix) and path not in PUBLIC_PREFIX_EXCEPTIONS:
            return True
    return False


def _csrf_skips(path: str) -> bool:
    if path in SKIP_PATHS:
        return True
    for prefix in SKIP_PREFIXES:
        if path.startswith(prefix) and path not in SKIP_PREFIX_EXCEPTIONS:
            return True
    return False


def _request(path: str, method: str = "POST", cookies: dict | None = None) -> Request:
    headers = [(b"content-type", b"application/x-www-form-urlencoded")]
    raw_cookies = b""
    if cookies:
        raw_cookies = b"; ".join(
            f"{k}={v}".encode() for k, v in cookies.items()
        )
        headers.append((b"cookie", raw_cookies))
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    return Request(scope)


async def _csrf_decision(path: str, cookies: dict | None = None) -> int:
    """Run the CSRF middleware and return the status it would produce."""
    seen: dict[str, bool] = {"called": False}

    async def call_next(_request):
        seen["called"] = True
        return JSONResponse({"ok": True})

    middleware = CSRFMiddleware(call_next)
    response = await middleware.dispatch(_request(path, cookies=cookies), call_next)
    return response.status_code


class TestAllowlistAgreement:
    async def test_every_public_mutating_endpoint_has_an_explicit_posture(
        self, client: AsyncClient
    ):
        routes = _app_routes(client)
        missing = []
        for path, methods in routes.items():
            if not _is_public(path):
                continue
            if not methods & CSRF_MUTATING_METHODS:
                continue
            if path not in PUBLIC_MUTATING_POSTURE:
                missing.append(path)
        assert missing == [], (
            "public mutating endpoints without a declared CSRF posture: "
            f"{sorted(missing)} — add them to PUBLIC_MUTATING_POSTURE"
        )

    async def test_declared_postures_exist_as_routes(self, client: AsyncClient):
        routes = _app_routes(client)
        unknown = [
            path
            for path in PUBLIC_MUTATING_POSTURE
            if path not in routes or not routes[path] & CSRF_MUTATING_METHODS
        ]
        assert unknown == [], f"posture table names routes that do not exist: {unknown}"

    async def test_a_csrf_skip_never_exempts_a_cookie_authenticated_endpoint(self):
        """The dangerous asymmetry: CSRF skips what auth still protects."""
        offenders = []
        for path in SKIP_PATHS:
            if path in (".", "/"):
                continue
            if not _is_public(path):
                offenders.append(path)
        # /docs, /openapi.json and /redoc are read-only documentation routes;
        # they are exempt from CSRF because CSRF only applies to mutating
        # methods, not because they are part of the public API surface.
        read_only_exceptions = {"/docs", "/openapi.json", "/redoc"}
        real_offenders = [p for p in offenders if p not in read_only_exceptions]
        assert real_offenders == [], (
            "CSRF skips paths that are not public in the auth allowlist: "
            f"{real_offenders}"
        )

    async def test_public_prefixes_have_matching_csrf_prefixes(self):
        """A prefix in one list must have a counterpart in the other."""
        assert "/scim" in SKIP_PREFIXES
        assert "/scim" in PUBLIC_PREFIXES
        assert "/scim/tokens" in SKIP_PREFIX_EXCEPTIONS
        assert "/scim/tokens" in PUBLIC_PREFIX_EXCEPTIONS


class TestCsrfDecisions:
    @pytest.mark.parametrize(
        "path,posture",
        [
            (path, posture)
            for path, posture in PUBLIC_MUTATING_POSTURE.items()
            if posture in {"skip", "challenge"}
        ],
    )
    async def test_declared_posture_matches_the_middleware(self, path: str, posture: str):
        status = await _csrf_decision(path)
        if posture == "skip":
            assert status == 200, f"{path} should not be CSRF-challenged"
        else:
            assert status == 403, f"{path} should require the double-submit token"

    async def test_refresh_is_conditional_on_the_credential(self):
        """Body credential → exempt; cookie credential → challenged."""
        assert await _csrf_decision(REFRESH_PATH) == 200
        challenged = await _csrf_decision(
            REFRESH_PATH, cookies={"vaeloom_rt": "anything"}
        )
        assert challenged == 403

    async def test_explicit_bearer_credentials_bypass_the_challenge(self):
        """A Bearer caller is CSRF-immune by construction."""
        request = _request("/api/v1/auth/mfa/verify")
        request.scope["headers"] = list(request.scope["headers"]) + [
            (b"authorization", b"Bearer token-value")
        ]
        seen = {"called": False}

        async def call_next(_request):
            seen["called"] = True
            return JSONResponse({"ok": True})

        middleware = CSRFMiddleware(call_next)
        response = await middleware.dispatch(request, call_next)
        assert response.status_code == 200
        assert seen["called"] is True

    async def test_scim_token_minting_is_not_csrf_skipped(self):
        """It is excluded from the SCIM prefix on purpose."""
        assert "/scim/tokens" not in SKIP_PATHS
        assert "/scim/tokens" in SKIP_PREFIX_EXCEPTIONS
        assert not _csrf_skips("/scim/tokens")


class TestMethodAndAuthBoundaries:
    @pytest.mark.parametrize(
        "method,path",
        [
            ("PUT", "/api/v1/auth/login"),
            ("DELETE", "/api/v1/auth/signup"),
            ("GET", "/api/v1/auth/saml/callback"),
            ("PUT", "/api/v1/auth/saml/callback"),
        ],
    )
    async def test_wrong_method_is_rejected(self, client: AsyncClient, method, path):
        res = await client.request(method, path)
        assert res.status_code == 405, res.text

    async def test_scim_token_minting_requires_authentication(self, client: AsyncClient):
        """Public for the SCIM protocol, but the mint is a tenant-admin action.

        The status is pinned exactly. ``in (401, 403)`` would pass whether the
        endpoint rejected the caller or merely confused them, and the repo's
        own rule is that a security assertion names one status.
        """
        res = await client.post("/scim/tokens", json={})
        assert res.status_code == 401, res.text

    async def test_admin_tenant_lifecycle_requires_authentication(
        self, client: AsyncClient
    ):
        """Suspending and restoring a tenant is an administrative action."""
        for action in ("suspend", "restore"):
            res = await client.post(
                f"/admin/tenants/00000000-0000-0000-0000-000000000000/{action}"
            )
            assert res.status_code == 401, f"{action}: {res.text}"

    @pytest.mark.parametrize(
        "method,path",
        [
            (
                "POST",
                "/api/v1/workspaces/00000000-0000-0000-0000-000000000000/invitations",
            ),
            (
                "GET",
                "/api/v1/workspaces/00000000-0000-0000-0000-000000000000/invitations",
            ),
            (
                "POST",
                "/api/v1/workspaces/00000000-0000-0000-0000-000000000000/invitations/"
                "00000000-0000-0000-0000-000000000000",
            ),
            ("POST", "/api/v1/workspaces/invitations/whatever/accept"),
            ("POST", "/api/v1/workspaces/invitations/whatever/decline"),
        ],
    )
    async def test_the_invitation_endpoints_require_authentication(
        self, client: AsyncClient, method, path
    ):
        """An invitation carries a capability; it does not replace identity.

        Every invitation route is authenticated, so an unauthenticated caller
        gets 401 -- including the accept route, which is the one an attacker
        would reach for. The accept path still checks the caller's tenant
        against the invitation's tenant; authentication alone is not enough to
        redeem someone else's invitation.
        """
        res = await client.request(method, path, json={} if method == "POST" else None)
        assert res.status_code == 401, res.text

    async def test_the_saml_entry_points_are_public_but_fail_closed(
        self, client: AsyncClient
    ):
        """``/saml/login`` is public, and refuses rather than redirecting.

        A public endpoint that cannot reach a configured IdP must say so and
        fail closed. Redirecting to an empty SSO URL, or answering 200 with a
        login form that has nowhere to post, would look like a working login
        page to a user and to a test.
        """
        res = await client.get("/api/v1/auth/saml/login")
        assert res.status_code == 503, res.text
        assert res.json()["error"]["code"] == "service_unavailable"

    async def test_the_saml_metadata_is_public(self, client: AsyncClient):
        """The IdP needs the metadata to configure itself; it has no credential."""
        res = await client.get("/api/v1/auth/saml/metadata")
        assert res.status_code == 200, res.text
        assert "EntityDescriptor" in res.text
