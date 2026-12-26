"""Guards around the documented local/e2e test accounts.

Those accounts are deterministic fixtures, not secrets. What must stay true is
that neither seed path can create them on a shared database, that the fixture
password can be overridden per environment, and that the demo hash is stored in
a form the login path can actually verify.

The seed script and the e2e launcher are standalone files rather than package
modules, so they are loaded by path.
"""

import asyncio
import importlib.util
import os
from pathlib import Path
from urllib.parse import urlsplit

import bcrypt
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SEED_PATH = REPO_ROOT / "apps" / "api" / "scripts" / "seed.py"
LAUNCHER_PATH = REPO_ROOT / "apps" / "web" / "e2e" / "api-launcher.py"

REMOTE_URL = "postgresql+asyncpg://u:p@db.example.com:5432/vaeloom"
SUPABASE_URL = (
    "postgresql+asyncpg://postgres.ref:pw@aws-0-us-east-1.pooler.supabase.com:6543/postgres"
)


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("sqlite+aiosqlite:///./dev.db", True),
        ("postgresql+asyncpg://vaeloom:vaeloom_dev@localhost:5432/vaeloom", True),
        ("postgresql+asyncpg://vaeloom:vaeloom_dev@127.0.0.1:5432/vaeloom", True),
        ("postgresql+asyncpg://user:pass@/dbname?host=/var/run/postgresql", True),
        ("postgresql+asyncpg://user:pass@/dbname?host=127.0.0.1&host=localhost", True),
        ("postgresql+asyncpg://user:pass@/dbname?host=localhost,127.0.0.1", True),
        ("postgresql+asyncpg://user:pass@/dbname?host=::1", True),
        ("postgresql+asyncpg://user:pass@/dbname?host=[::1]:5432", True),
        (REMOTE_URL, False),
        (SUPABASE_URL, False),
        ("postgresql+asyncpg://user:pass@/dbname?host=remote.example:5432", False),
        ("postgresql+asyncpg://user:pass@/dbname?host=127.0.0.1&host=remote.example", False),
        ("postgresql+asyncpg://user:pass@/dbname?host=/var/run/postgresql,db.example.com", False),
        ("postgresql+asyncpg://user:pass@/dbname?host=::ffff:192.0.2.10", False),
        ("postgresql+asyncpg://user:pass@/dbname?host=[2001:db8::1]:5432", False),
        ("postgresql+asyncpg://user:pass@/dbname?host=:5432", False),
        ("postgresql+asyncpg://localhost:p/ss@db.example.com:5432/vaeloom", False),
        ("postgresql+asyncpg://u@localhost/app?password=p#ss&host=remote.example:5432", False),
        (
            "postgresql+asyncpg:///vaeloom?dsn=postgresql%3A%2F%2Fu%3Ap%40db.example.com%3A5432%2Fvaeloom",
            False,
        ),
        (
            "postgresql+asyncpg:///vaeloom?dsn=postgresql%3A%2F%2Flocalhost%3A5432%2Fvaeloom",
            True,
        ),
    ],
)
def test_seed_guard_treats_only_local_targets_as_safe(monkeypatch, url: str, expected: bool):
    monkeypatch.delenv("PGHOST", raising=False)
    seed = _load(SEED_PATH, "vaeloom_seed_guard_predicate")
    assert seed.is_local_database(url) is expected


def test_seed_refuses_a_remote_database(monkeypatch):
    monkeypatch.setenv("DATABASE__URL", REMOTE_URL)
    monkeypatch.delenv("ALLOW_REMOTE_SEED", raising=False)
    seed = _load(SEED_PATH, "vaeloom_seed_refuses_remote")
    with pytest.raises(SystemExit) as excinfo:
        asyncio.run(seed.seed())
    remote_host = urlsplit(REMOTE_URL).hostname
    assert remote_host == "db.example.com"
    assert f"authority host '{remote_host}'" in str(excinfo.value)


def test_demo_password_hash_is_bcrypt_and_verifies(monkeypatch):
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    seed = _load(SEED_PATH, "vaeloom_seed_hash_default")
    assert seed.DEMO_PASSWORD_HASH.startswith("$2")
    assert bcrypt.checkpw(b"demo1234", seed.DEMO_PASSWORD_HASH.encode())


def test_demo_password_can_be_overridden_per_environment(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "EnvSpecificDemo!42")
    seed = _load(SEED_PATH, "vaeloom_seed_hash_override")
    assert bcrypt.checkpw(b"EnvSpecificDemo!42", seed.DEMO_PASSWORD_HASH.encode())


def test_demo_email_can_be_overridden_per_environment(monkeypatch):
    monkeypatch.setenv("DEMO_EMAIL", "custom-demo@vaeloom.app")
    seed = _load(SEED_PATH, "vaeloom_seed_email_override")
    assert seed.DEMO_EMAIL == "custom-demo@vaeloom.app"


def test_demo_email_normalization(monkeypatch):
    monkeypatch.setenv("DEMO_EMAIL", "  Demo@Vaeloom.App  ")
    seed = _load(SEED_PATH, "vaeloom_seed_email_norm")
    assert seed.DEMO_EMAIL == "demo@vaeloom.app"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DEMO_EMAIL", ""),
        ("DEMO_EMAIL", "   "),
        ("DEMO_PASSWORD", ""),
        ("DEMO_PASSWORD", " \t\n "),
    ],
)
def test_seed_rejects_blank_demo_credentials(monkeypatch, name, value):
    monkeypatch.delenv("DEMO_EMAIL", raising=False)
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    monkeypatch.setenv(name, value)

    with pytest.raises(SystemExit) as excinfo:
        _load(SEED_PATH, f"vaeloom_seed_blank_{name.lower()}")

    assert f"{name} is set but blank" in str(excinfo.value)


def test_seed_guard_respects_pghost_fallback(monkeypatch):
    seed = _load(SEED_PATH, "vaeloom_seed_pghost_check")
    # When URL has no host, fallback to PGHOST
    url_no_host = "postgresql+asyncpg:///vaeloom"

    monkeypatch.delenv("PGHOST", raising=False)
    assert seed.is_local_database(url_no_host) is True

    monkeypatch.setenv("PGHOST", "localhost")
    assert seed.is_local_database(url_no_host) is True

    monkeypatch.setenv("PGHOST", "/var/run/postgresql")
    assert seed.is_local_database(url_no_host) is True

    monkeypatch.setenv("PGHOST", "db.example.com")
    assert seed.is_local_database(url_no_host) is False


def test_launcher_guard_respects_pghost_fallback(monkeypatch):
    launcher = _load(LAUNCHER_PATH, "vaeloom_launcher_pghost_check")
    url_no_host = "postgresql+asyncpg:///vaeloom"

    monkeypatch.delenv("PGHOST", raising=False)
    assert launcher.is_local_database(url_no_host) is True

    monkeypatch.setenv("PGHOST", "localhost")
    assert launcher.is_local_database(url_no_host) is True

    monkeypatch.setenv("PGHOST", "/var/run/postgresql")
    assert launcher.is_local_database(url_no_host) is True

    monkeypatch.setenv("PGHOST", "db.example.com")
    assert launcher.is_local_database(url_no_host) is False


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("sqlite+aiosqlite:///./e2e.db", True),
        ("postgresql+asyncpg://vaeloom:vaeloom_dev@localhost:5432/vaeloom", True),
        ("postgresql+asyncpg://user:pass@/dbname?host=/var/run/postgresql", True),
        ("postgresql+asyncpg://user:pass@/dbname?host=127.0.0.1&host=localhost", True),
        ("postgresql+asyncpg://user:pass@/dbname?host=localhost,127.0.0.1", True),
        ("postgresql+asyncpg://user:pass@/dbname?host=::1", True),
        ("postgresql+asyncpg://user:pass@/dbname?host=[::1]:5432", True),
        (REMOTE_URL, False),
        (SUPABASE_URL, False),
        ("postgresql+asyncpg://user:pass@/dbname?host=remote.example:5432", False),
        ("postgresql+asyncpg://user:pass@/dbname?host=127.0.0.1&host=remote.example", False),
        ("postgresql+asyncpg://user:pass@/dbname?host=/var/run/postgresql,db.example.com", False),
        ("postgresql+asyncpg://user:pass@/dbname?host=::ffff:192.0.2.10", False),
        ("postgresql+asyncpg://user:pass@/dbname?host=[2001:db8::1]:5432", False),
        ("postgresql+asyncpg://user:pass@/dbname?host=:5432", False),
        ("postgresql+asyncpg://localhost:p/ss@db.example.com:5432/vaeloom", False),
        ("postgresql+asyncpg://u@localhost/app?password=p#ss&host=remote.example:5432", False),
        (
            "postgresql+asyncpg:///vaeloom?dsn=postgresql%3A%2F%2Fu%3Ap%40db.example.com%3A5432%2Fvaeloom",
            False,
        ),
        (
            "postgresql+asyncpg:///vaeloom?dsn=postgresql%3A%2F%2Flocalhost%3A5432%2Fvaeloom",
            True,
        ),
    ],
)
def test_launcher_guard_treats_only_local_targets_as_safe(monkeypatch, url: str, expected: bool):
    monkeypatch.delenv("PGHOST", raising=False)
    launcher = _load(LAUNCHER_PATH, "vaeloom_e2e_launcher_predicate")
    assert launcher.is_local_database(url) is expected


CREDENTIAL_ENV_VARS = (
    "TEST_EMAIL",
    "TEST_PASSWORD",
    "DEMO_EMAIL",
    "DEMO_PASSWORD",
    "OUTSIDER_EMAIL",
    "OUTSIDER_PASSWORD",
    "ONBOARDING_EMAIL",
    "ONBOARDING_PASSWORD",
)


@pytest.mark.parametrize("name", CREDENTIAL_ENV_VARS)
def test_launcher_rejects_blank_fixture_credentials(monkeypatch, name):
    for var in CREDENTIAL_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv(name, "   " if name.endswith("_EMAIL") else "")

    with pytest.raises(SystemExit) as excinfo:
        _load(LAUNCHER_PATH, f"vaeloom_e2e_launcher_blank_{name.lower()}")

    assert f"{name} is set but blank" in str(excinfo.value)


def test_launcher_credentials_are_env_overridable(monkeypatch):
    monkeypatch.setenv("TEST_PASSWORD", "EnvSpecificE2E!42")
    monkeypatch.setenv("DEMO_PASSWORD", "EnvSpecificDemo!42")
    launcher = _load(LAUNCHER_PATH, "vaeloom_e2e_launcher_env")
    assert launcher.E2E_USERS[0][1] == "EnvSpecificE2E!42"
    assert launcher.E2E_USERS[1][1] == "EnvSpecificDemo!42"


def test_launcher_forces_the_in_memory_redis_backends(monkeypatch):
    """A remote Redis in `.env` once starved the API event loop during e2e.

    The launcher must blank all three variables -- deletion would be undone by
    ``load_dotenv(override=False)``. Asserted through the same tuple the product
    reads, so a new Redis variable is a conscious change here too.
    """
    monkeypatch.setenv("REDIS_URL", "redis://remote-upstash.example:6379/0")
    monkeypatch.setenv("REDIS__URL", "redis://remote-upstash.example:6379/0")
    monkeypatch.setenv("RATE_LIMIT_REDIS_URL", "redis://remote-upstash.example:6379/0")

    launcher = _load(LAUNCHER_PATH, "vaeloom_e2e_launcher_redis")
    launcher._force_in_memory_redis()

    for name in ("REDIS_URL", "REDIS__URL", "RATE_LIMIT_REDIS_URL"):
        assert name in os.environ, f"{name} was deleted; load_dotenv would refill it"
        assert os.environ[name] == ""


def test_launcher_raises_the_login_budget_for_the_local_suite(monkeypatch):
    """The e2e suite logs in faster than the 10/min brute-force budget allows.

    Pinned through the product's own resolver: if the decorator or the
    middleware's lookup changes shape, this fails here instead of surfacing as a
    429 in an unrelated Playwright spec.
    """
    from api.middleware.rate_limit import RATE_LIMIT_ATTR, _resolve_rate_limit
    from api.routers import auth as auth_routes

    endpoint = auth_routes.login
    original = getattr(endpoint, RATE_LIMIT_ATTR)
    # Register the original for teardown; this test mutates a process singleton.
    monkeypatch.setattr(endpoint, RATE_LIMIT_ATTR, original)

    launcher = _load(LAUNCHER_PATH, "vaeloom_e2e_launcher_login_budget")
    launcher._raise_login_rate_limit_for_e2e()

    config = _resolve_rate_limit(auth_routes.login)
    assert config is not None, "the login endpoint no longer carries a rate limit"
    assert config[1] == 60
    assert config[0] > original[0]


def test_launcher_skips_seeding_on_remote_database_when_unauthorized(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE__URL", REMOTE_URL)
    monkeypatch.delenv("ALLOW_REMOTE_SEED", raising=False)
    launcher = _load(LAUNCHER_PATH, "vaeloom_e2e_launcher_skip_remote")
    asyncio.run(launcher._seed_e2e_user())
    captured = capsys.readouterr()
    assert "refusing to seed e2e credentials into non-local database" in captured.out
    assert "ALLOW_REMOTE_SEED is unset" in captured.out


def test_launcher_skips_when_database_url_alias_is_remote(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE__URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", REMOTE_URL)
    monkeypatch.delenv("ALLOW_REMOTE_SEED", raising=False)
    launcher = _load(LAUNCHER_PATH, "vaeloom_e2e_launcher_alias_remote")
    asyncio.run(launcher._seed_e2e_user())
    captured = capsys.readouterr()
    assert "refusing to seed e2e credentials into non-local database" in captured.out


def test_non_local_diagnostics_report_source():
    seed = _load(SEED_PATH, "vaeloom_seed_diagnostics")
    remote_host = urlsplit(REMOTE_URL).hostname
    assert remote_host == "db.example.com"
    assert f"authority host '{remote_host}'" in seed.get_non_local_endpoint(REMOTE_URL)
    assert "query host 'remote.example:5432'" in seed.get_non_local_endpoint(
        "postgresql+asyncpg:///db?host=remote.example:5432"
    )
    assert "dsn parameter" in seed.get_non_local_endpoint(
        "postgresql+asyncpg:///db?dsn=postgresql%3A%2F%2Fu%3Ap%40db.example.com%3A5432%2Fdb"
    )
