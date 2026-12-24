"""Verifies the committed static OpenAPI spec (docs/backend/openapi.yaml)
matches the live application schema.

The committed spec is generated with ``ENTERPRISE_ROUTES_ENABLED=1`` (see
``scripts/gen_openapi.py``): it documents the whole public surface, not the MVP
subset that boots by default. Exact path equality therefore has to compare
against an enterprise-enabled app, which this module builds in a subprocess so
the flag cannot leak into the rest of the suite.

NOTE: path is lowercase to match the git-tracked file exactly — this test
silently skipped on case-sensitive Linux CI when it referenced docs/Backend.
"""
import functools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "docs" / "backend" / "openapi.yaml"


@functools.lru_cache(maxsize=1)
def _enterprise_surface_paths() -> frozenset[str]:
    """Path set of the app with enterprise routers mounted.

    A subprocess is the only honest way to ask: settings are read at import
    time and routers are mounted once, so flipping the env var in-process after
    ``api.main`` has been imported by another test would not remount anything.
    """
    env = dict(os.environ)
    env["ENTERPRISE_ROUTES_ENABLED"] = "1"
    src = str(REPO_ROOT / "apps" / "api" / "src")
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    marker = "__OPENAPI_PATHS__"
    code = (
        "import json, api.main;"
        f"print({marker!r} + json.dumps(sorted(api.main.app.openapi()['paths'])))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if proc.returncode != 0:
        raise AssertionError(
            "Could not build the enterprise-enabled OpenAPI surface:\n"
            f"stdout:\n{proc.stdout[-4000:]}\nstderr:\n{proc.stderr[-4000:]}"
        )
    for line in proc.stdout.splitlines():
        if line.startswith(marker):
            return frozenset(json.loads(line[len(marker):]))
    raise AssertionError(f"Enterprise app emitted no {marker} line:\n{proc.stdout[-4000:]}")


@pytest.mark.skipif(not SPEC_PATH.exists(), reason="docs/Backend/openapi.yaml not present — run scripts/gen_openapi.py first")
class TestOpenApiSpec:
    def _live_spec(self) -> dict:
        import api.main
        return api.main.app.openapi()

    def test_spec_file_exists(self):
        assert SPEC_PATH.exists(), "docs/Backend/openapi.yaml missing — regenerate with scripts/gen_openapi.py"

    def test_spec_paths_match_live_app(self):
        committed = yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))
        committed_paths = set(committed["paths"])
        live_paths = set(_enterprise_surface_paths())

        assert committed_paths == live_paths, (
            f"Path set drifted: only-in-committed={committed_paths - live_paths} "
            f"only-in-live={live_paths - committed_paths}"
        )

        # The default (enterprise-off) app is a subset. Every route it mounts
        # must still be in the committed spec with the same methods.
        live = self._live_spec()
        for path, methods in live["paths"].items():
            assert path in committed_paths, f"{path} missing from committed spec"
            committed_methods = committed["paths"][path]
            for method in methods:
                assert method.lower() in committed_methods, (
                    f"Method {method.upper()} missing for {path} in committed spec"
                )

    def test_approval_endpoints_documented(self):
        committed = yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))
        paths = committed["paths"]
        assert "/api/v1/approvals" in paths
        assert "/api/v1/approvals/{approval_id}/approve" in paths
        assert "/api/v1/approvals/{approval_id}/reject" in paths
        assert "/api/v1/consent/grant" in paths
        assert "/api/v1/gdpr/delete" in paths

    def test_versions_match(self):
        from api.config import settings
        committed = yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))
        assert committed["info"]["version"] == settings.service_version

    # ── Contract hardening (spec-only; mirrors middleware/rate_limit.py) ──
    # RateLimitMiddleware returns 429 + Retry-After for every rate-limited
    # request; only SKIP_PATHS (/health, /health/ready, /docs, /openapi.json,
    # /redoc) are exempt. Auth is custom middleware (Bearer JWT), so the
    # generator declares components/securitySchemes/BearerAuth explicitly.
    _RATE_LIMIT_SKIP_PATHS = frozenset(
        {"/health", "/health/ready", "/docs", "/openapi.json", "/redoc"}
    )
    _HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}

    def _operations(self, committed: dict):
        for path, path_item in committed["paths"].items():
            if not isinstance(path_item, dict):
                continue
            for method, operation in path_item.items():
                if method.lower() in self._HTTP_METHODS and isinstance(operation, dict):
                    yield path, method, operation

    def test_bearer_security_scheme_declared(self):
        committed = yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))
        schemes = committed.get("components", {}).get("securitySchemes", {})
        assert "BearerAuth" in schemes, "components/securitySchemes/BearerAuth missing"
        assert schemes["BearerAuth"]["type"] == "http"
        assert schemes["BearerAuth"]["scheme"] == "bearer"

    def test_rate_limited_operations_document_429(self):
        committed = yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))
        missing = [
            f"{method.upper()} {path}"
            for path, method, op in self._operations(committed)
            if path not in self._RATE_LIMIT_SKIP_PATHS
            and "429" not in (op.get("responses") or {})
        ]
        assert not missing, f"Operations missing 429 response: {missing[:10]}"

    def test_429_responses_carry_retry_after(self):
        committed = yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))
        bad = [
            f"{method.upper()} {path}"
            for path, method, op in self._operations(committed)
            if "429" in (op.get("responses") or {})
            and "Retry-After"
            not in ((op["responses"]["429"].get("headers") or {}))
        ]
        assert not bad, f"429 responses missing Retry-After header: {bad[:10]}"

    def test_rate_limit_skip_paths_have_no_429(self):
        # Guards parity with RateLimitMiddleware.SKIP_PATHS: exempt probes
        # must not advertise a 429 they can never emit.
        committed = yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))
        unexpected = [
            f"{method.upper()} {path}"
            for path, method, op in self._operations(committed)
            if path in self._RATE_LIMIT_SKIP_PATHS
            and "429" in (op.get("responses") or {})
        ]
        assert not unexpected, f"Exempt paths must not document 429: {unexpected}"
