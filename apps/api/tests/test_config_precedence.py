"""Configuration precedence: an explicit environment must never be overruled.

Two separate defects let a local run write to a shared database, and both are
covered here.

1. `Settings._resolve_from_secret_manager` assigned every managed secret over the
   top of the already-parsed settings via `object.__setattr__`. Setting
   `DATABASE__URL` to a local SQLite file had no effect when a secret manager was
   enabled, because the override happened after Pydantic read the environment.

2. `alembic/env.py` consulted `DATABASE_URL` (single underscore) before
   `DATABASE__URL`. Both are present in the local `.env`, so Alembic used the
   alias even when the canonical name had been pointed somewhere else. Since
   `command.upgrade` runs at boot, that is a write to a database the developer
   did not select.

These are regression tests for data safety, not for configuration convenience.
"""

import importlib
import os
import sys
from pathlib import Path

import pytest

SQLITE = "sqlite+aiosqlite:///./precedence-test.db"
MANAGED = "postgresql+asyncpg://managed-host:5432/shared"


class _StubSecretManager:
    """Returns a distinct, recognisable value per managed key.

    A single shared value would make it impossible to tell which field was
    written, and an assertion like the one below would pass or fail for the
    wrong reason.
    """

    DEFAULTS = {
        "JWT_SECRET": "managed-jwt",
        "LLM_API_KEY": "managed-llm",
        "ENCRYPTION_KEY": "managed-encryption",
        "STORAGE_ACCESS_KEY": "managed-access",
        "STORAGE_SECRET_KEY": "managed-storage-key",
        "DATABASE_URL": MANAGED,
    }

    def __init__(self, overrides: dict | None = None):
        self.requested: list[str] = []
        self.values = {**self.DEFAULTS, **(overrides or {})}

    def get_secret(self, key: str):
        self.requested.append(key)
        return self.values.get(key)


def _fresh_settings(monkeypatch, **env):
    """Import a pristine `api.config` with a controlled environment.

    `api.config` calls `load_dotenv` at import time, which would re-inject the
    developer's real `.env` (containing live `DATABASE_URL` and friends) and
    decide the outcome of these assertions. `load_dotenv` is therefore stubbed
    out, and the env vars that matter are cleared before the import.
    """
    for key in (
        "VAELOOM_TARGET_URL",
        "DATABASE__URL",
        "DATABASE_URL",
        "DATABASE_MIGRATION__URL",
        "INFISICAL_ENABLED",
        "JWT_SECRET",
        "ENCRYPTION_KEY",
        "LLM_API_KEY",
        "STORAGE_ACCESS_KEY",
        "STORAGE_SECRET_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    import dotenv

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)

    # Importing a fresh module replaces the parent package's `config`
    # attribute, which monkeypatch does not track via `delitem(sys.modules)`.
    # Register the original value so teardown restores both references.
    import api as api_pkg

    if hasattr(api_pkg, "config"):
        monkeypatch.setattr(api_pkg, "config", api_pkg.config)

    for name in [n for n in list(sys.modules) if n.startswith("api.config")]:
        monkeypatch.delitem(sys.modules, name, raising=False)
    module = importlib.import_module("api.config")
    return module, module.settings



# â”€â”€ the secret manager must fill gaps, not overrule â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


def test_secret_manager_does_not_override_explicit_database_url(monkeypatch):
    module, settings = _fresh_settings(monkeypatch, DATABASE__URL=SQLITE)

    sm = _StubSecretManager()
    settings._resolve_from_secret_manager(sm)

    assert settings.database__url == SQLITE, (
        "an explicit DATABASE__URL must survive the secret manager; "
        f"got {settings.database__url!r}"
    )


def test_secret_manager_does_not_override_explicit_jwt_secret(monkeypatch):
    _, settings = _fresh_settings(monkeypatch, JWT_SECRET="x" * 48)

    settings._resolve_from_secret_manager(_StubSecretManager())

    assert settings.jwt_secret == "x" * 48


def test_secret_manager_still_fills_unset_values(monkeypatch):
    """The fix must not disable the secret manager entirely.

    A resolver that refuses to set anything would break every deployment that
    relies on it, trading one bug for a worse one.
    """
    _, settings = _fresh_settings(monkeypatch, JWT_SECRET="x" * 48)

    sm = _StubSecretManager()
    settings._resolve_from_secret_manager(sm)

    assert settings.database__url == MANAGED, "unset database__url should be filled"
    assert settings.storage_secret_key == "managed-storage-key"
    assert settings.jwt_secret == "x" * 48, "explicit value must still win"


def test_secret_manager_ignores_none_values(monkeypatch):
    _, settings = _fresh_settings(monkeypatch, DATABASE__URL=SQLITE)

    class _Empty:
        def get_secret(self, key):
            return None

    before = settings.database__url
    settings._resolve_from_secret_manager(_Empty())
    assert settings.database__url == before


# â”€â”€ alembic must prefer the canonical variable â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


def test_env_candidates_include_repo_root_when_cwd_is_apps_api(monkeypatch):
    """`make dev-be` runs from apps/api; the repo-root `.env` must still load."""
    import api.config as config_mod

    repo_root = Path(__file__).resolve().parents[3]
    monkeypatch.chdir(repo_root / "apps" / "api")
    candidates = [p.resolve() for p in config_mod._env_file_candidates()]
    assert (repo_root / ".env").resolve() in candidates


def test_load_env_files_does_not_override_explicit_env(monkeypatch, tmp_path):
    import api.config as config_mod

    env_file = tmp_path / ".env"
    env_file.write_text("VAELOOM_ENV_LOADER_PROBE=from-file\n", encoding="utf-8")
    monkeypatch.setattr(config_mod, "_env_file_candidates", lambda: [env_file])
    monkeypatch.delenv("VAELOOM_ENV_LOADER_PROBE", raising=False)
    try:
        config_mod._load_env_files()
        assert os.environ["VAELOOM_ENV_LOADER_PROBE"] == "from-file"

        monkeypatch.setenv("VAELOOM_ENV_LOADER_PROBE", "explicit")
        config_mod._load_env_files()
        assert os.environ["VAELOOM_ENV_LOADER_PROBE"] == "explicit"
    finally:
        os.environ.pop("VAELOOM_ENV_LOADER_PROBE", None)


def test_alembic_prefers_canonical_database_url(monkeypatch):
    """`DATABASE__URL` must beat the `DATABASE_URL` alias.

    Checking the alias first is what let the `.env` value win over an
    operator's explicit choice, sending DDL to the wrong instance.
    """
    monkeypatch.setenv("DATABASE__URL", SQLITE)
    monkeypatch.setenv("DATABASE_URL", MANAGED)
    monkeypatch.delenv("VAELOOM_TARGET_URL", raising=False)

    env_py = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "alembic", "env.py"
    )
    assert os.path.exists(env_py), f"alembic/env.py not found at {env_py}"

    source = open(env_py, encoding="utf-8").read()
    canonical = source.index('os.environ.get("DATABASE__URL")')
    alias = source.index('os.environ.get("DATABASE_URL")')
    assert canonical < alias, (
        "alembic/env.py checks DATABASE_URL before DATABASE__URL, so the alias "
        "silently wins"
    )


def test_alembic_target_url_still_wins(monkeypatch):
    """VAELOOM_TARGET_URL is the deliberate migrator override and stays first."""
    monkeypatch.setenv("VAELOOM_TARGET_URL", "postgresql+asyncpg://owner/owner")
    monkeypatch.setenv("DATABASE__URL", SQLITE)
    monkeypatch.setenv("DATABASE_URL", MANAGED)

    env_py = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "alembic", "env.py"
    )
    source = open(env_py, encoding="utf-8").read()
    assert source.index('os.environ.get("VAELOOM_TARGET_URL")') < source.index(
        'os.environ.get("DATABASE__URL")'
    )


# -- shared URL normalization (backfill finding 19) --------------------------


def test_normalize_database_url_rewrites_driver_and_sslmode():
    from api.config import normalize_database_url

    assert (
        normalize_database_url("postgresql://u:p@host:5432/db?sslmode=require")
        == "postgresql+asyncpg://u:p@host:5432/db?ssl=require"
    )
    assert (
        normalize_database_url("postgresql+asyncpg://u:p@host/db?sslmode=disable")
        == "postgresql+asyncpg://u:p@host/db?ssl=disable"
    )
    assert normalize_database_url(SQLITE) == SQLITE
    assert normalize_database_url(None) is None


def test_settings_normalize_migration_url(monkeypatch):
    _, settings = _fresh_settings(
        monkeypatch,
        DATABASE_MIGRATION__URL="postgresql://owner:pw@db.internal:5432/vaeloom?sslmode=require",
    )

    assert (
        settings.database_migration__url
        == "postgresql+asyncpg://owner:pw@db.internal:5432/vaeloom?ssl=require"
    )


def test_secret_manager_normalizes_managed_database_url(monkeypatch):
    _, settings = _fresh_settings(monkeypatch)
    sm = _StubSecretManager(
        {
            "DATABASE_URL": "postgresql://managed-host:5432/shared?sslmode=require",
        }
    )

    settings._resolve_from_secret_manager(sm)

    assert (
        settings.database__url
        == "postgresql+asyncpg://managed-host:5432/shared?ssl=require"
    )


def _load_alembic_env(monkeypatch, module_name: str):
    """Import `alembic/env.py` after taking its process-environment snapshot."""
    import importlib.util

    env_py = Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    source = env_py.read_text(encoding="utf-8")
    assert "normalize_database_url(url)" in source

    import dotenv

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    spec = importlib.util.spec_from_file_location(module_name, env_py)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _clear_database_env(monkeypatch):
    for name in (
        "VAELOOM_TARGET_URL",
        "DATABASE__URL",
        "DATABASE_MIGRATION__URL",
        "DATABASE_URL",
        "VAELOOM_VERIFY_ACTIVE",
        "ALLOW_REMOTE_DDL",
        "CI",
    ):
        monkeypatch.delenv(name, raising=False)


def test_alembic_process_migration_url_beats_runtime_url(monkeypatch):
    """In deployment both URLs are process vars; the owner URL must run DDL."""
    _clear_database_env(monkeypatch)
    monkeypatch.setenv("DATABASE__URL", "postgresql+asyncpg://runtime:pw@localhost:5432/runtime")
    monkeypatch.setenv(
        "DATABASE_MIGRATION__URL", "postgresql+asyncpg://owner:pw@localhost:5432/owner"
    )
    alembic_env = _load_alembic_env(monkeypatch, "alembic_env_process_migration")

    assert "owner" in alembic_env.get_database_url()


def test_alembic_explicit_database_url_beats_dotenv_migration_url(monkeypatch):
    """A local .env migrator URL must not overrule an exported DATABASE__URL."""
    _clear_database_env(monkeypatch)
    monkeypatch.setenv("DATABASE__URL", "postgresql+asyncpg://runtime:pw@localhost:5432/runtime")
    alembic_env = _load_alembic_env(monkeypatch, "alembic_env_explicit_runtime")

    # Simulate a value that load_dotenv() inserted after the process snapshot.
    monkeypatch.setenv(
        "DATABASE_MIGRATION__URL", "postgresql+asyncpg://owner:pw@localhost:5432/owner"
    )
    assert "runtime" in alembic_env.get_database_url()


def test_alembic_target_url_beats_process_migration_url(monkeypatch):
    _clear_database_env(monkeypatch)
    monkeypatch.setenv(
        "DATABASE_MIGRATION__URL", "postgresql+asyncpg://owner:pw@localhost:5432/owner"
    )
    monkeypatch.setenv(
        "VAELOOM_TARGET_URL", "postgresql+asyncpg://explicit:pw@localhost:5432/explicit"
    )
    alembic_env = _load_alembic_env(monkeypatch, "alembic_env_explicit_target")

    assert "explicit" in alembic_env.get_database_url()


def test_database_helpers_normalize_resolved_urls(monkeypatch):
    import api.database as database_mod

    monkeypatch.delenv("VAELOOM_TARGET_URL", raising=False)
    monkeypatch.setattr(
        database_mod,
        "settings",
        type(
            "S",
            (),
            {
                "database_migration__url": "postgresql://owner:pw@db.internal/db?sslmode=require",
                "database__url": SQLITE,
            },
        )(),
    )

    assert (
        database_mod._migration_url()
        == "postgresql+asyncpg://owner:pw@db.internal/db?ssl=require"
    )
    assert (
        database_mod._target_url()
        == "postgresql+asyncpg://owner:pw@db.internal/db?ssl=require"
    )
