"""End-to-end checks for ``scripts/seed_enterprise.py``.

The seed script is a standalone file that patches SQLite type shims before
importing the ORM, so these tests drive it in a subprocess exactly as a
developer would. Running it in-process would let a previously imported model
module leak PostgreSQL column types into the SQLite run.
"""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import bcrypt
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "apps" / "api" / "scripts" / "seed_enterprise.py"
SUPABASE_URL = (
    "postgresql+asyncpg://postgres.ref:pw@aws-0-us-east-1.pooler.supabase.com:6543/postgres"
)


def _run(db_url: str, *args: str, allow_remote: bool = False) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["DATABASE__URL"] = db_url
    env.pop("ALLOW_REMOTE_SEED", None)
    if allow_remote:
        env["ALLOW_REMOTE_SEED"] = "1"
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _payload(stdout: str) -> dict:
    """Parse the JSON object the script prints before its guidance block."""
    start = stdout.index("{")
    end = stdout.index("\n}", start) + 2
    return json.loads(stdout[start:end])


def test_seed_refuses_a_remote_database():
    result = _run(SUPABASE_URL, "--email", "refused@vaeloom.test")

    assert result.returncode != 0
    assert "REFUSED" in (result.stdout + result.stderr)
    assert "ALLOW_REMOTE_SEED" in (result.stdout + result.stderr)


def test_seed_creates_tenant_admin_workspace_and_scim_token(tmp_path):
    db_path = tmp_path / "enterprise.db"
    result = _run(
        f"sqlite+aiosqlite:///{db_path.as_posix()}",
        "--email",
        "owner@acme.test",
        "--password",
        "a-strong-local-password",
        "--tenant-slug",
        "acme-test",
    )
    assert result.returncode == 0, result.stderr
    payload = _payload(result.stdout)

    conn = sqlite3.connect(db_path)
    try:
        tenant = conn.execute(
            "SELECT id, slug, plan FROM tenants WHERE slug = ?", ("acme-test",)
        ).fetchone()
        assert tenant is not None
        assert str(tenant[0]) == payload["tenant_id"]
        assert tenant[2] == "enterprise"

        user = conn.execute(
            "SELECT id, tenant_id, password_hash, email_verified FROM users WHERE email = ?",
            ("owner@acme.test",),
        ).fetchone()
        assert user is not None
        assert str(user[1]) == payload["tenant_id"]
        assert user[3] == 1
        assert bcrypt.checkpw(b"a-strong-local-password", user[2].encode())

        membership = conn.execute(
            "SELECT role FROM workspace_users WHERE workspace_id = ? AND user_id = ?",
            (payload["workspace_id"], str(user[0])),
        ).fetchone()
        assert membership == ("admin",)

        stored = conn.execute(
            "SELECT tenant_id, token_hash FROM tenant_scim_tokens"
        ).fetchall()
        assert len(stored) == 1
        assert str(stored[0][0]) == payload["tenant_id"]
        assert stored[0][1] == hashlib.sha256(
            payload["scim_token"].encode()
        ).hexdigest()
    finally:
        conn.close()


def test_seed_rerun_does_not_duplicate_the_tenant_or_membership(tmp_path):
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'enterprise.db').as_posix()}"
    args = ("--email", "owner@acme.test", "--tenant-slug", "acme-test")

    first = _run(db_url, *args)
    second = _run(db_url, *args)
    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert _payload(first.stdout)["tenant_id"] == _payload(second.stdout)["tenant_id"]

    conn = sqlite3.connect(tmp_path / "enterprise.db")
    try:
        counts = {
            table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("tenants", "users", "workspaces", "workspace_users")
        }
        assert counts == {
            "tenants": 1,
            "users": 1,
            "workspaces": 1,
            "workspace_users": 1,
        }
        # Tokens are minted per run on purpose: the raw value is shown once and
        # only its hash is stored, so a re-run cannot recover the earlier token.
        assert conn.execute("SELECT count(*) FROM tenant_scim_tokens").fetchone()[0] == 2
    finally:
        conn.close()
