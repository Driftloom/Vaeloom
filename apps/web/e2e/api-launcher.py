"""E2E/dev API launcher.

Bootstraps missing SQLite tables (consent_records etc. — no model owns them)
and seeds the deterministic e2e user inside the app lifespan. The historical
prometheus-fastapi-instrumentator 7.1.0 / FastAPI 0.141 `_IncludedRouter`
monkeypatch was removed after bumping pfi to >=8.0.1 (fixed upstream in
v8.0.1, 2026-06-22). This file lives under apps/web/e2e so CI checkouts
include it.
"""

import os
import sqlite3
import sys
from pathlib import Path

_api_src = str(Path(__file__).resolve().parents[2] / "apps" / "api" / "src")
if _api_src not in sys.path:
    sys.path.insert(0, _api_src)



# ── Raw-SQL table bootstrap ──────────────────────────────────────────────────
# Tables that are queried by raw SQL but owned by NO SQLAlchemy model and by
# no migration that runs on SQLite (consent_records, scheduled_jobs,
# job_executions, recommendations, knowledge_*, notification_*, ...).
#
# PostgreSQL deployments get them via alembic; SQLite dev/e2e DBs need them
# created explicitly or /consent/me and /scheduler/jobs return 500s.
#
# The list is NOT duplicated here: `api.sqlite_schema` is the app's copy, and
# the app's own boot path calls it. This launcher used to carry its own
# three-table copy, which is why the running app was missing them -- the
# e2e path was bootstrapped and the documented `pnpm dev:be` path was not.
from api.sqlite_schema import SQLITE_ONLY_TABLE_DDL as _DDL


def ensure_sqlite_tables() -> None:
    url = os.environ.get("DATABASE__URL", "sqlite+aiosqlite:///./dev.db")
    if not url.startswith("sqlite"):
        return
    path = url.split("///", 1)[-1]

    # Start every run from an empty database.
    #
    # `e2e.db` is a repo-root file that nothing deleted, so each run inherited the
    # previous run's rows. That was survivable while the suite wrote only isolated
    # fixtures; it stopped being survivable once chat history moved server-side.
    # Visual baselines stopped meaning anything first: the `memory` and `schedule`
    # @375 shots were rendering rows an earlier spec left behind, so the committed
    # pixels had baked another test's leakage into the expected image. Selectors
    # stopped being unique second, because the chat thread rail now accumulates a
    # thread per run. Both surface as product bugs and are not.
    #
    # The reset lives here rather than in a Playwright `globalSetup` hook because
    # this function is what opens the file, so it is the one place guaranteed to run
    # before anything reads it. The `-wal` and `-shm` sidecars go too: reattaching
    # them to a fresh database resurrects rows.
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(path + suffix)
        except FileNotFoundError:
            pass
        except OSError:
            # A locked sidecar means another process still holds the database, which
            # is a real problem — but not one this function should mask by silently
            # running against a stale file.
            print(f"[api-launcher] could not remove {path + suffix}", flush=True)

    conn = sqlite3.connect(path)
    try:
        for ddl in _DDL:
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()


def _env_required_nonblank(name: str, default: str) -> str:
    """Use the default only when unset; fail fast on an explicitly blank value.

    Same rule as `scripts/seed.py` and `e2e/helpers.ts`: a blank CI secret must
    not silently fall back to the published fixture password or create an
    account with a blank email/password.
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    if not raw.strip():
        raise SystemExit(f"{name} is set but blank; unset it or provide a value.")
    return raw


# ── E2E user seeding ─────────────────────────────────────────────────────────
# A fresh checkout has no dev.db; Playwright specs log in as this account.
# Runs INSIDE the wrapped lifespan so /health only turns OK once the user
# exists — no race between Playwright readiness and the first login.
# Defaults keep the zero-config local/CI path working. Every value can be
# overridden per environment, so a shared deployment never has to reuse the
# published fixture password.
E2E_USERS = [
    (
        _env_required_nonblank("TEST_EMAIL", "audit@vaeloom.test").strip().lower(),
        _env_required_nonblank("TEST_PASSWORD", "AuditPass123!"),
        "E2E Audit",
    ),
    (
        _env_required_nonblank("DEMO_EMAIL", "demo@vaeloom.app").strip().lower(),
        _env_required_nonblank("DEMO_PASSWORD", "demo1234"),
        "Demo User",
    ),
    # A deliberately foreign principal. An organization invitation is a
    # tenant-scoped edge, so the "non-member cannot read or revoke another
    # tenant's invitations" assertion needs a caller that no entitlement can
    # place inside the organization's tenant. This one is never re-pointed.
    (
        _env_required_nonblank("OUTSIDER_EMAIL", "outsider@vaeloom.test").strip().lower(),
        _env_required_nonblank("OUTSIDER_PASSWORD", "OutsiderPass123!"),
        "Outsider E2E",
    ),
    # The onboarding wizard is destructive by design (reset wipes the
    # enrollment). It gets its own principal so a failed step can never leave
    # the shared accounts stuck in the wizard.
    (
        _env_required_nonblank("ONBOARDING_EMAIL", "onboarding@vaeloom.test").strip().lower(),
        _env_required_nonblank("ONBOARDING_PASSWORD", "OnboardPass123!"),
        "Onboarding E2E",
    ),
]


LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _is_local_endpoint(h: str) -> bool:
    """Helper to check if a single host endpoint is local (loopback or unix socket)."""
    h = h.strip().lower()
    if not h:
        return False
    if h.startswith("/"):
        return True
    if h.startswith("[") and "]" in h:
        h = h[1 : h.index("]")]
    elif h.count(":") > 1:
        pass  # Bare IPv6 literal
    elif ":" in h:
        h = h.split(":", 1)[0]
    return h in LOCAL_HOSTS


def _query_values(query_dict: dict, key: str) -> list[str]:
    """Helper to read single- or multi-valued entries from SQLAlchemy URL.query."""
    val = query_dict.get(key)
    if val is None:
        return []
    if isinstance(val, (list, tuple)):
        return [str(v) for v in val]
    return [str(val)]


def get_non_local_endpoint(url: str, _depth: int = 0) -> str | None:
    """Returns None if local, or a safe description of the non-local target."""
    if _depth > 2:
        return "excessive dsn recursion"
    if not url or url.startswith("sqlite"):
        return None

    try:
        from sqlalchemy.engine import make_url

        sa_url = make_url(url)
        if sa_url.get_backend_name() == "sqlite":
            return None
        authority_host = (sa_url.host or "").lower()
    except Exception:
        return "unparseable database url"

    if authority_host and authority_host not in LOCAL_HOSTS:
        return f"authority host '{authority_host}'"

    # Evaluate query parameters using SQLAlchemy URL.query (matching engine semantics)
    for dsn_val in _query_values(sa_url.query, "dsn"):
        nested = get_non_local_endpoint(dsn_val, _depth + 1)
        if nested:
            return f"dsn parameter ({nested})"

    query_hosts = []
    for host_val in _query_values(sa_url.query, "host"):
        for part in host_val.split(","):
            part = part.strip().lower()
            if part:
                query_hosts.append(part)

    for h in query_hosts:
        if not _is_local_endpoint(h):
            return f"query host '{h}'"

    if not authority_host and not query_hosts:
        pghost = os.environ.get("PGHOST", "").strip()
        if pghost:
            for part in pghost.split(","):
                if not _is_local_endpoint(part):
                    return f"PGHOST '{part.strip().lower()}'"

    return None


def is_local_database(url: str, _depth: int = 0) -> bool:
    """True for SQLite and loopback database targets.

    The accounts above carry documented default passwords. Seeding them into a
    shared or cloud database would publish working credentials, so this mirrors
    the Alembic remote-DDL guard (`apps/api/alembic/env.py`).
    Evaluates the authority host, query host parameters, nested dsn parameters,
    and the PGHOST fallback.
    """
    return get_non_local_endpoint(url, _depth) is None


async def _seed_memory_type_packs() -> None:
    from sqlalchemy import select

    from api.database import async_session_factory
    from api.models.schema import MemoryTypePack
    from api.services.memory_type_packs import CAREER_PACK_SLUG, CAREER_TYPES

    async with async_session_factory() as db:
        existing = await db.scalar(
            select(MemoryTypePack).where(MemoryTypePack.slug == CAREER_PACK_SLUG)
        )
        if existing is None:
            db.add(
                MemoryTypePack(
                    slug=CAREER_PACK_SLUG,
                    version=1,
                    label="Career",
                    types=list(CAREER_TYPES),
                    is_active=True,
                )
            )
            await db.commit()
            print(f"[api-launcher] seeded memory type pack {CAREER_PACK_SLUG}")


async def _seed_e2e_user() -> None:
    try:
        from api.config import settings

        settings_url = getattr(settings, "database__url", None)
    except Exception:
        settings_url = None

    db_url = (
        os.environ.get("DATABASE__URL")
        or os.environ.get("DATABASE_URL")
        or settings_url
        or "sqlite+aiosqlite:///./dev.db"
    )
    non_local = get_non_local_endpoint(db_url)
    allow_remote = os.environ.get("ALLOW_REMOTE_SEED", "").lower() in ("1", "true", "yes")
    if non_local and not allow_remote:
        print(
            "[api-launcher] refusing to seed e2e credentials into non-local database "
            f"({non_local}); skipping (ALLOW_REMOTE_SEED is unset)",
            flush=True,
        )
        return

    from fastapi import HTTPException

    from api.database import async_session_factory
    from api.services.auth_service import AuthService

    await _seed_memory_type_packs()

    from sqlalchemy import delete, select

    from api.models.schema import OnboardingState, Tenant, User

    async with async_session_factory() as db:
        for user_tuple in E2E_USERS:
            try:
                await AuthService().signup(*user_tuple, db=db)
                await db.commit()
                print(f"[api-launcher] seeded user {user_tuple[0]}")
            except HTTPException as exc:
                if exc.status_code == 409:
                    print(f"[api-launcher] user {user_tuple[0]} already present")
                else:
                    raise

            # Signup now creates an incomplete OnboardingState, and /auth/me
            # sends any account that has such a row to /onboarding. Every e2e
            # spec's login() helper awaits /workspace/<id> and would time out.
            # These fixture accounts are fully provisioned here (user, personal
            # workspace, owner membership) and represent accounts that predate
            # onboarding -- which /auth/me documents as "no row = complete" --
            # so remove the row rather than fabricate completed step state.
            fixture_user_ids = select(User.id).where(User.email == user_tuple[0])
            await db.execute(
                delete(OnboardingState).where(
                    OnboardingState.user_id.in_(fixture_user_ids)
                )
            )
            await db.commit()

        fixture_emails = [entry[0] for entry in E2E_USERS]
        principals = {
            email: (user_id, tenant_id)
            for email, user_id, tenant_id in (
                await db.execute(
                    select(User.email, User.id, User.tenant_id).where(
                        User.email.in_(fixture_emails)
                    )
                )
            ).all()
        }

        # An organization invitation is a tenant-scoped edge:
        # accept_invitation refuses a redeemer from another tenant with 403
        # invitation_tenant_mismatch, and workspace-invitation adoption is the
        # only product path into a tenant. The recipient principal must
        # therefore already live in the inviter's tenant for the org-invitation
        # specs to exercise it. It keeps its own workspace -- sharing a tenant
        # is not organization membership. The outsider principal is deliberately
        # left in its own tenant so the cross-tenant denial assertions stay real.
        audit = principals.get(E2E_USERS[0][0])
        second = principals.get(E2E_USERS[1][0])
        if audit and second and second[1] != audit[1]:
            second_user = await db.get(User, second[0])
            if second_user is not None:
                second_user.tenant_id = audit[1]
                await db.commit()
                print(
                    f"[api-launcher] moved {E2E_USERS[1][0]} into the "
                    f"{E2E_USERS[0][0]} tenant"
                )

        # The A6 tenant limiter budgets 120 requests/minute per user on the
        # free plan. That is a production blast-radius control; this suite is
        # one principal making bursty sequential navigation (a single spec can
        # issue ~60 API calls), so a full sweep exhausts the bucket and
        # unrelated route specs then fail with "Rate limit exceeded" while
        # waiting for their heading. Enforcement is covered by the limiter's
        # own backend tests, so the fixture tenants carry the documented
        # entitlement override (resolve_quota reads tenants.settings) instead
        # of racing the production default.
        fixture_tenant_ids = {
            tenant_id
            for (tenant_id,) in (
                await db.execute(
                    select(User.tenant_id).where(User.email.in_(fixture_emails))
                )
            ).all()
        }
        for tenant_id in fixture_tenant_ids:
            if tenant_id is None:
                continue
            tenant = await db.get(Tenant, tenant_id)
            if tenant is None:
                continue
            tenant_settings = dict(tenant.settings or {})
            tenant_settings["rate_limits"] = {
                "per_user_per_minute": 10_000,
                "tenant_per_minute": 100_000,
            }
            tenant.settings = tenant_settings
        await db.commit()


def _wrap_lifespan_with_seeding(app) -> None:
    from contextlib import asynccontextmanager

    original = app.router.lifespan_context

    @asynccontextmanager
    async def seeded_lifespan(inner_app):
        async with original(inner_app):
            try:
                await _seed_e2e_user()
            except Exception as exc:  # noqa: BLE001 — never block dev boot
                print(f"[api-launcher] e2e seeding skipped: {exc}")
            yield

    app.router.lifespan_context = seeded_lifespan


def _raise_login_rate_limit_for_e2e() -> None:
    """Raise outer IP flood budgets for this local e2e process.

    ``POST /api/v1/auth/login`` is decorated at 10 requests/minute per IP,
    ``POST /api/v1/auth/refresh`` at 20 requests/minute, and un-decorated
    endpoints (notably ``GET /api/v1/auth/me`` hit on every login and route
    load) default to ``settings.rate_limit_requests`` (60/min when no ``.env``
    overrides it, as in GitHub Actions). One Playwright worker exercises 58
    specs from ``127.0.0.1`` in rapid succession, so without this E2E-only
    override the suite trips the IP limiter and surfaces 429s as login or route
    timeouts.

    Production defaults in ``api.config`` and ``api.routers.auth`` stay
    untouched; the caller gates this on ``is_local_database`` — the same
    predicate that guards fixture seeding.
    """
    from api.main import app
    from api.middleware.rate_limit import RATE_LIMIT_ATTR, RateLimitMiddleware
    from api.routers import auth as auth_routes

    # `@wraps` copies the decorated function's __dict__ onto the wrapper, so the
    # value the resolver reads first lives on the wrapper itself.
    setattr(auth_routes.login, RATE_LIMIT_ATTR, (1_000, 60))
    setattr(auth_routes.refresh, RATE_LIMIT_ATTR, (1_000, 60))

    # Raise the outer `RateLimitMiddleware` default budget before uvicorn builds
    # the middleware stack (matching the 10,000 req/min fixture-tenant budget).
    for mw in app.user_middleware:
        if mw.cls is RateLimitMiddleware:
            mw.kwargs["requests_per_minute"] = 10_000
    cur = app.middleware_stack
    while cur is not None:
        if isinstance(cur, RateLimitMiddleware):
            cur.default_max_requests = 10_000
        cur = getattr(cur, "app", None)


def _force_in_memory_redis() -> None:
    """Point the launcher's Redis settings at the in-memory backends.

    A local `.env` may point Redis at a remote instance (Upstash). CI has no
    Redis at all, so it exercises the in-memory rate-limit backend and the
    in-process CSRF store. Locally, the same `.env` sent every rate-limit check
    to a remote host and each call waited on the socket timeout. In one e2e run
    that starved the API event loop -- dashboard requests took 17-28 s, two
    ``/api/v1/onboarding`` GETs never answered, and the CSRF middleware's Redis
    write could land while its in-memory validation read missed, turning a valid
    reset POST into a 403.

    Empty strings (not deletion) are deliberate: ``api.config``'s
    ``load_dotenv(override=False)`` refills an unset variable from `.env`, while
    an empty one stays empty. Both select the in-memory fallbacks CI uses.
    """
    for redis_var in ("REDIS_URL", "REDIS__URL", "RATE_LIMIT_REDIS_URL"):
        os.environ[redis_var] = ""


def main() -> None:
    import uvicorn

    # Repo-root `.env` and `apps/api/.env` are loaded by api.config via
    # load_dotenv(override=False) with explicit VAELOOM_TARGET_URL pointing at
    # Supabase Postgres. In SQLite mode that leaks the migration engine onto a
    # different database than the runtime engine, so create_all runs against
    # Postgres while runtime queries hit SQLite ("no such table" errors).
    # Force both runtime and migration URLs onto the SQLite target before importing api.
    _db_url = os.environ.get("DATABASE__URL", "sqlite+aiosqlite:///./dev.db")
    if _db_url.startswith("sqlite"):
        os.environ["DATABASE__URL"] = _db_url
        os.environ["DATABASE_URL"] = _db_url
        os.environ["VAELOOM_TARGET_URL"] = _db_url
        os.environ["DATABASE_MIGRATION__URL"] = _db_url

    _force_in_memory_redis()

    ensure_sqlite_tables()

    from api.main import app  # noqa: E402  (path set up by caller)

    if is_local_database(_db_url):
        _raise_login_rate_limit_for_e2e()

    _wrap_lifespan_with_seeding(app)

    # Port is configurable because 8000 is not reliably free. On a machine where
    # another stack already answers there - a Docker container publishing 8000,
    # for instance - a hard-coded port makes this launcher fail with EADDRINUSE,
    # and the resulting Playwright failures look like application bugs because
    # the web app quietly proxies to whatever *is* on 8000.
    #
    # VAELOOM_E2E_API_PORT must match whatever the Next.js rewrite targets
    # (INTERNAL_API_URL, or NEXT_PUBLIC_API_URL in apps/web/.env.local).
    port = int(os.environ.get("VAELOOM_E2E_API_PORT", "8000"))
    host = os.environ.get("VAELOOM_E2E_API_HOST", "127.0.0.1")
    uvicorn.run(app, host=host, port=port, server_header=False)


if __name__ == "__main__":
    main()
