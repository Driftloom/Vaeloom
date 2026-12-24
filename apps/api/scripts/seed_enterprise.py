"""Seed a local enterprise tenant, admin user, workspace, and SCIM token.

This is the fixture behind ``docs/enterprise/Local-Enterprise-Profile.md``. It
creates real rows through the ORM (not a mock), so the minted SCIM token works
against ``/scim/v2/*`` and the admin account works against
``POST /scim/tokens``.

Local-only by design: the script creates an account with a documented default
password, so it refuses a non-local database unless ``ALLOW_REMOTE_SEED=1`` is
set explicitly (same guard as ``scripts/seed.py``).

Usage (from the repository root):

    uv run --project apps/api python apps/api/scripts/seed_enterprise.py
    uv run --project apps/api python apps/api/scripts/seed_enterprise.py \
        --email admin@acme.test --password 'change-me-please'

The raw SCIM token is printed exactly once. Only its SHA-256 hash is stored.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import bcrypt  # noqa: E402
from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

DEFAULT_TENANT_SLUG = "acme"
DEFAULT_TENANT_NAME = "Acme (local)"
DEFAULT_EMAIL = "enterprise-admin@vaeloom.test"
DEFAULT_PASSWORD = os.environ.get("ENTERPRISE_ADMIN_PASSWORD", "enterprise1234")
DEFAULT_WORKSPACE = "Acme Workspace"
DEFAULT_TOKEN_NAME = "Local SCIM token"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-slug", default=DEFAULT_TENANT_SLUG)
    parser.add_argument("--tenant-name", default=DEFAULT_TENANT_NAME)
    parser.add_argument(
        "--tenant-domain",
        default=None,
        help="Verified email domain for SAML JIT (defaults to the --email domain).",
    )
    parser.add_argument("--email", default=DEFAULT_EMAIL)
    parser.add_argument("--password", default=DEFAULT_PASSWORD)
    parser.add_argument("--workspace-name", default=DEFAULT_WORKSPACE)
    parser.add_argument("--token-name", default=DEFAULT_TOKEN_NAME)
    parser.add_argument(
        "--reset-password",
        action="store_true",
        help="Reset the password hash if the admin user already exists.",
    )
    return parser.parse_args()


async def _set_guc(db: AsyncSession, dialect: str, **values: object) -> None:
    """Set transaction-scoped RLS GUCs on PostgreSQL; no-op on SQLite."""
    if dialect != "postgresql":
        return
    for key, value in values.items():
        await db.execute(
            text(f"SELECT set_config('app.{key}', :value, true)"), {"value": str(value)}
        )


async def seed(args: argparse.Namespace) -> dict[str, str]:
    db_url = (
        os.environ.get("DATABASE__URL")
        or os.environ.get("DATABASE_URL")
        or "sqlite+aiosqlite:///./dev.db"
    )
    if db_url.startswith("sqlite"):
        # Model columns capture PostgreSQL dialect types at class-definition
        # time; install the SQLite shims before importing them.
        from api.sqlite_compat import install_sqlite_type_shims

        install_sqlite_type_shims()

    # Imported after the shims: seed.py imports api.models at module level.
    from seed import is_local_database

    if not is_local_database(db_url) and os.environ.get(
        "ALLOW_REMOTE_SEED", ""
    ).lower() not in ("1", "true", "yes"):
        raise SystemExit(
            "REFUSED: seed_enterprise.py creates an admin account with a "
            "documented default password. Point DATABASE__URL at SQLite or "
            "localhost, or set ALLOW_REMOTE_SEED=1 for a disposable "
            "environment and --password <unique value>."
        )

    from api.models.schema import (  # imported lazily so --help stays fast
        Base,
        Tenant,
        TenantScimToken,
        User,
        Workspace,
        WorkspaceUser,
    )

    email = args.email.strip().lower()
    domain = (args.tenant_domain or email.rsplit("@", 1)[-1]).strip().lower()
    password_hash = bcrypt.hashpw(args.password.encode(), bcrypt.gensalt()).decode()
    engine = create_async_engine(db_url, echo=False)
    dialect = engine.dialect.name
    session_factory = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    try:
        if dialect == "sqlite":
            # Postgres deployments must go through Alembic (RLS policies are not
            # part of Base.metadata), so create_all is a local convenience only.
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)

        async with session_factory() as db:
            await _set_guc(db, dialect, lookup_slug=args.tenant_slug, lookup_email=email)

            tenant = (
                await db.execute(select(Tenant).where(Tenant.slug == args.tenant_slug))
            ).scalar_one_or_none()
            if tenant is None:
                tenant = Tenant(
                    name=args.tenant_name,
                    slug=args.tenant_slug,
                    domain=domain,
                    domain_verified_at=datetime.now(UTC),
                    plan="enterprise",
                    features=["sso", "scim"],
                )
                db.add(tenant)
                await db.flush()
            else:
                # Idempotent local profile: make the demo domain usable for SAML
                # JIT without re-creating the tenant. A real deployment proves
                # the domain by DNS/HTTP challenge instead.
                changed = False
                if not tenant.domain:
                    tenant.domain = domain
                    changed = True
                if tenant.domain_verified_at is None:
                    tenant.domain_verified_at = datetime.now(UTC)
                    changed = True
                if changed:
                    await db.flush()

            await _set_guc(db, dialect, tenant_id=tenant.id)

            user = (
                await db.execute(select(User).where(func.lower(User.email) == email))
            ).scalar_one_or_none()
            if user is not None and user.tenant_id != tenant.id:
                raise SystemExit(
                    f"REFUSED: {email} already belongs to tenant {user.tenant_id}, "
                    f"not {tenant.id}. Choose another --email."
                )
            if user is None:
                user = User(
                    email=email,
                    password_hash=password_hash,
                    display_name=email.split("@")[0],
                    tenant_id=tenant.id,
                    auth_provider="email",
                    email_verified=True,
                    failed_login_attempts=0,
                    mfa_enabled=False,
                    consent_version="2026-v1",
                )
                db.add(user)
                await db.flush()
            elif args.reset_password:
                user.password_hash = password_hash

            await _set_guc(db, dialect, user_id=user.id)

            workspace = (
                await db.execute(
                    select(Workspace).where(
                        Workspace.user_id == user.id,
                        Workspace.name == args.workspace_name,
                    )
                )
            ).scalar_one_or_none()
            if workspace is None:
                workspace = Workspace(user_id=user.id, name=args.workspace_name)
                db.add(workspace)
                await db.flush()

            membership = (
                await db.execute(
                    select(WorkspaceUser).where(
                        WorkspaceUser.workspace_id == workspace.id,
                        WorkspaceUser.user_id == user.id,
                    )
                )
            ).scalar_one_or_none()
            if membership is None:
                db.add(
                    WorkspaceUser(
                        workspace_id=workspace.id,
                        user_id=user.id,
                        role="admin",
                    )
                )

            raw_token = f"scim_{secrets.token_urlsafe(32)}"
            db.add(
                TenantScimToken(
                    tenant_id=tenant.id,
                    token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                    name=args.token_name,
                )
            )
            await db.commit()

            return {
                "database": db_url,
                "tenant_id": str(tenant.id),
                "tenant_slug": tenant.slug,
                "workspace_id": str(workspace.id),
                "admin_email": email,
                "admin_password": args.password,
                "scim_token": raw_token,
            }
    finally:
        await engine.dispose()


def main() -> None:
    result = asyncio.run(seed(_parse_args()))
    print(json.dumps(result, indent=2))
    print(
        "\nNext:\n"
        "  $env:ENTERPRISE_ROUTES_ENABLED = '1'\n"
        "  $env:SCIM_TOKEN = '<scim_token from above>'\n"
        "  # Then call /scim/v2/Users with: Authorization: Bearer $env:SCIM_TOKEN\n"
        "  # Admin login: POST /api/v1/auth/login with admin_email/admin_password,\n"
        "  # then POST /scim/tokens to mint another tenant-scoped token.\n"
        "  # See docs/enterprise/Local-Enterprise-Profile.md.\n"
    )


if __name__ == "__main__":
    main()
