"""End-to-end checks for the showcase seed (``scripts/seed.py``).

The seed is what ``pnpm demo`` runs, so it has to produce an account that the
real login path accepts and a workspace the dashboard can render. It used to
create a user with ``tenant_id = NULL`` and a workspace with no
``workspace_users`` row, which predates tenancy and cannot authenticate into
anything. It also imported the ORM before installing the SQLite type shims, so
it crashed on ``ARRAY`` before writing a row.

Driven in a subprocess, like ``test_seed_enterprise.py``: importing the ORM in
this process first would hide the shim-ordering bug the test exists to catch.
"""

import ast
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import bcrypt

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "apps" / "api" / "scripts" / "seed.py"


def _career_pack_types() -> frozenset[str]:
    """The canonical memory-type vocabulary, without importing the ORM.

    Importing ``api.services.memory_type_packs`` here would pull the ORM models,
    which crash before the SQLite shims are installed -- the exact bug this
    module's subprocess isolation exists to expose. The vocabulary is a plain
    tuple literal, so ``ast`` reads it off the source instead.
    """
    source = (REPO_ROOT / "apps/api/src/api/services/memory_type_packs.py").read_text(
        encoding="utf-8"
    )

    def _names(targets):
        for target in targets:
            if isinstance(target, ast.Name):
                yield target.id

    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign) and "CAREER_TYPES" in _names(node.targets):
            return frozenset(ast.literal_eval(node.value))
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == "CAREER_TYPES":
            return frozenset(ast.literal_eval(node.value))
    raise AssertionError("CAREER_TYPES not found in memory_type_packs.py")


def _run(db_url: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["DATABASE__URL"] = db_url
    env.pop("DATABASE_URL", None)
    env.pop("ALLOW_REMOTE_SEED", None)
    # The API's .env is not read by this script, but a shell that exports live
    # credentials must not leak them into a throwaway database.
    env["DEMO_EMAIL"] = "demo@vaeloom.test"
    env["DEMO_PASSWORD"] = "demo1234"
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _counts(db_path: Path, workspace_id: str) -> dict[str, int]:
    conn = sqlite3.connect(db_path)
    try:
        return {
            table: conn.execute(
                f"SELECT count(*) FROM {table} WHERE workspace_id = ?", (workspace_id,)
            ).fetchone()[0]
            for table in (
                "documents",
                "document_chunks",
                "embeddings",
                "memory_records",
                "memories",
                "agents",
                "entities",
                "relationships",
                "knowledge_nodes",
                "knowledge_edges",
                "resumes",
                "applications",
                "schedule_events",
                "agent_actions",
            )
        }
    finally:
        conn.close()


def test_seed_creates_a_tenant_scoped_account_that_can_log_in(tmp_path):
    db_path = tmp_path / "demo.db"
    result = _run(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    assert result.returncode == 0, result.stdout + result.stderr

    conn = sqlite3.connect(db_path)
    try:
        user = conn.execute(
            "SELECT id, tenant_id, password_hash, status FROM users WHERE email = ?",
            ("demo@vaeloom.test",),
        ).fetchone()
        assert user is not None
        user_id, tenant_id, password_hash, status = user
        assert tenant_id is not None, "demo user has no tenant; tenancy was never applied"
        assert status == "ACTIVE"
        assert bcrypt.checkpw(b"demo1234", password_hash.encode())

        tenant = conn.execute(
            "SELECT kind, status FROM tenants WHERE id = ?", (tenant_id,)
        ).fetchone()
        assert tenant == ("personal", "ACTIVE")

        workspace = conn.execute(
            "SELECT id, name FROM workspaces WHERE user_id = ?", (user_id,)
        ).fetchone()
        assert workspace is not None
        workspace_id, workspace_name = workspace

        membership = conn.execute(
            "SELECT role FROM workspace_users WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, user_id),
        ).fetchone()
        assert membership == ("owner",), "the dashboard lists workspaces by membership"

        counts = _counts(db_path, workspace_id)
        assert all(count > 0 for count in counts.values()), counts
        assert workspace_name

        # The showcase pages read specific tables; a seed that fills only the
        # extraction tables renders an empty app. These mirror what the UI
        # queries: the dashboard lists `agents` + `memories`, the memory pages
        # and hybrid search query `memories`, the graph page reads
        # `knowledge_nodes` / `knowledge_edges`, and the resume builder reads
        # `resumes` looking for a `master` variant.
        assert counts["memories"] == 6, counts
        assert counts["document_chunks"] >= 2, counts
        assert counts["embeddings"] >= 8, counts
        assert counts["agents"] >= 3, counts
        assert counts["knowledge_nodes"] >= 5, counts
        assert counts["knowledge_edges"] >= 4, counts
        assert counts["resumes"] >= 2, counts

        conn.row_factory = sqlite3.Row
        memories = conn.execute(
            "SELECT type, status, tenant_id, user_id, title, content, content_hash, tags, embedding, vector_id "
            "FROM memories WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()
        pack_types = _career_pack_types()
        for row in memories:
            assert row["status"] == "active", (
                "seeded memories must be 'active': the list defaults admit "
                "READY/active, but memory search (vector + keyword) filters "
                "active/superseded only -- a READY seed row is list-visible "
                "yet search-invisible"
            )
            assert row["embedding"] is not None and row["vector_id"], "seeded memories must have embedding + vector_id parity"
            assert row["type"] in pack_types, (
                f"{row['type']!r} is not a legal career-pack type; the memory "
                "service would reject it as a write"
            )
            assert row["tenant_id"] == tenant_id, "memory rows must be tenant-scoped"
            assert row["user_id"] == user_id
            assert row["title"] and row["content"] and row["content_hash"]

        has_master = conn.execute(
            "SELECT count(*) FROM resumes WHERE workspace_id = ? AND variant_type = 'master'",
            (workspace_id,),
        ).fetchone()[0]
        assert has_master == 1, "the resume builder anchors on the master variant"
    finally:
        conn.close()


def test_seed_is_idempotent(tmp_path):
    db_path = tmp_path / "demo.db"
    db_url = f"sqlite+aiosqlite:///{db_path.as_posix()}"

    first = _run(db_url)
    second = _run(db_url)
    assert first.returncode == 0, first.stdout + first.stderr
    assert second.returncode == 0, second.stdout + second.stderr

    conn = sqlite3.connect(db_path)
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
        # Content rows are keyed by fixed ids, so a re-run updates rather than
        # duplicates. This is what makes `pnpm demo` safe to run repeatedly.
        assert (
            conn.execute(
                "SELECT count(*) FROM documents WHERE workspace_id = "
                "(SELECT id FROM workspaces LIMIT 1)"
            ).fetchone()[0]
            == 1
        )
        for table, expected in (
            ("document_chunks", 2),
            ("embeddings", 8),
            ("memories", 6),
            ("agents", 3),
            ("knowledge_nodes", 5),
            ("knowledge_edges", 4),
            ("resumes", 2),
        ):
            assert (
                conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == expected
            ), f"{table} duplicated on re-run"
    finally:
        conn.close()
