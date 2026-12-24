"""SQLite bootstrap for the tables no SQLAlchemy model owns.

``Base.metadata.create_all`` makes every table a model declares. It cannot
make the tables that exist only in the Alembic chain -- ``consent_records``,
``scheduled_jobs``, ``recommendations`` and a dozen others that migration
``0002_microservice_tables`` and ``0046_totp_mfa_and_scim_tokens`` create
from raw SQL.

On PostgreSQL the chain runs, so those tables exist. On SQLite the chain is
skipped (it is PostgreSQL-only: ``0001_initial_schema`` declares JSONB and
ARRAY columns that SQLite cannot render), so they do not. The app then
answers 500 on every endpoint that touches one -- ``/api/v1/consent/me``
being the first a user meets, because Workspace Settings loads it.

This module is the app's copy of that bootstrap. The e2e launcher
(``apps/web/e2e/api-launcher.py``) had its own private list of three tables
for exactly this reason; it now imports this one, so there is a single
definition of what SQLite needs.

The DDL mirrors the Alembic definitions, with PostgreSQL types mapped to
their SQLite equivalents: UUID -> TEXT, JSONB -> TEXT, ``Vector(1536)`` ->
TEXT, ``now()`` -> ``CURRENT_TIMESTAMP``.
"""

from __future__ import annotations

# Order matters: a table with a foreign key is declared after its target.
SQLITE_ONLY_TABLE_DDL: tuple[str, ...] = (
    # ── 0002_microservice_tables.py ─────────────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS analytics_events (
        id TEXT PRIMARY KEY,
        name VARCHAR(120) NOT NULL,
        properties TEXT,
        tenant_id VARCHAR(255),
        user_id VARCHAR(255),
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS iam_users (
        id TEXT PRIMARY KEY,
        email VARCHAR(255) NOT NULL UNIQUE,
        display_name VARCHAR(255) NOT NULL,
        tenant_id VARCHAR(255) NOT NULL,
        active INTEGER DEFAULT 1,
        created_at TIMESTAMP,
        updated_at TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS iam_user_roles (
        user_id TEXT NOT NULL REFERENCES iam_users(id) ON DELETE CASCADE,
        role_id TEXT NOT NULL,
        PRIMARY KEY (user_id, role_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS job_executions (
        id TEXT PRIMARY KEY,
        job_id TEXT NOT NULL REFERENCES scheduled_jobs(id) ON DELETE CASCADE,
        status VARCHAR(20) NOT NULL,
        started_at TIMESTAMP,
        finished_at TIMESTAMP,
        status_code INTEGER,
        error TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS knowledge_edges (
        id TEXT PRIMARY KEY,
        source_id TEXT NOT NULL REFERENCES knowledge_nodes(id) ON DELETE CASCADE,
        target_id TEXT NOT NULL REFERENCES knowledge_nodes(id) ON DELETE CASCADE,
        relationship VARCHAR(100) NOT NULL,
        weight REAL DEFAULT 1.0,
        properties TEXT DEFAULT '{}',
        workspace_id TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS knowledge_nodes (
        id TEXT PRIMARY KEY,
        label VARCHAR(255) NOT NULL,
        type VARCHAR(50) NOT NULL,
        description TEXT,
        importance REAL DEFAULT 0.5,
        properties TEXT DEFAULT '{}',
        embedding TEXT,
        tenant_id VARCHAR(255) NOT NULL,
        workspace_id TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS notification_device_tokens (
        token VARCHAR(500) PRIMARY KEY,
        payload TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS notification_subscribers (
        id TEXT PRIMARY KEY,
        url VARCHAR(1000) NOT NULL,
        tenant_id VARCHAR(255),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS notification_templates (
        id TEXT PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        subject VARCHAR(500),
        body TEXT NOT NULL,
        channel VARCHAR(20) NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS recommendation_feedback (
        id TEXT PRIMARY KEY,
        recommendation_id TEXT NOT NULL,
        user_id VARCHAR(255),
        tenant_id VARCHAR(255),
        useful INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS recommendations (
        id TEXT PRIMARY KEY,
        user_id VARCHAR(255) NOT NULL,
        tenant_id VARCHAR(255),
        items TEXT NOT NULL,
        model_version VARCHAR(100),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS scheduled_jobs (
        id TEXT PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        type VARCHAR(20) NOT NULL,
        cron VARCHAR(100) NOT NULL,
        method VARCHAR(10),
        url VARCHAR(1000),
        event VARCHAR(255),
        payload TEXT,
        headers TEXT,
        status VARCHAR(20) NOT NULL DEFAULT 'active',
        last_run_at TIMESTAMP,
        next_run_at TIMESTAMP,
        tenant_id VARCHAR(255),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_preference_vectors (
        user_id VARCHAR(255) NOT NULL,
        tenant_id VARCHAR(255) NOT NULL,
        preference_vector TEXT,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, tenant_id)
    )
    """,
    # ── 0046_totp_mfa_and_scim_tokens.py ───────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS consent_records (
        id TEXT PRIMARY KEY,
        user_id VARCHAR(255) NOT NULL,
        tenant_id VARCHAR(255),
        scope VARCHAR(50) NOT NULL,
        granted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        revoked_at TIMESTAMP,
        ip_address VARCHAR(64)
    )
    """,
)


def sqlite_only_table_names() -> tuple[str, ...]:
    """The table names this bootstrap creates."""
    names = []
    for statement in SQLITE_ONLY_TABLE_DDL:
        # "CREATE TABLE IF NOT EXISTS <name>"
        parts = statement.strip().split()
        names.append(parts[5])
    return tuple(names)


async def ensure_sqlite_tables(engine) -> None:
    """Create the no-model tables on a SQLite engine, if they are missing.

    Idempotent: every statement is ``CREATE TABLE IF NOT EXISTS``, so this is
    safe to run on every boot and against an existing database.
    """
    from sqlalchemy import text

    async with engine.begin() as conn:
        for statement in SQLITE_ONLY_TABLE_DDL:
            await conn.execute(text(statement))
