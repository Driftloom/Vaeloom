import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..errors import ApiError
from ..models.schema import Tenant, User, Workspace, WorkspaceInvitation, WorkspaceUser
from ..roles import normalize_role


class ProvisioningError(Exception):
    pass


@dataclass
class SignupProvisioning:
    """Rows created (or joined) for one signup, inside the caller's transaction."""

    user: User
    tenant: Tenant
    workspace: Workspace
    invitation: WorkspaceInvitation | None
    role: str
    created_tenant: bool


class TenantProvisioner:
    def __init__(self):
        self._provisioning_status: dict[str, dict] = {}

    async def provision_for_signup(
        self,
        db: AsyncSession,
        *,
        email: str,
        password_hash: str,
        display_name: str | None,
        invite_token: str | None = None,
    ) -> SignupProvisioning:
        """Provision the tenant, user, workspace and membership for a signup.

        Two paths, one transaction:

        * ``invite_token`` — the invitation is the authority. The user is
          created in the **inviting** tenant, the invitation is consumed
          atomically, and the invited workspace membership is written. No
          personal tenant is created.
        * no token — a distinct personal tenant, a default workspace and an
          ``owner`` membership are created. The shared ``default`` tenant is
          never reused.

        RLS context is set transaction-locally before each insert: the pre-auth
        lookup GUCs unlock the rows this path is allowed to see, then the
        freshly minted identity bootstraps ``app.tenant_id``/``app.user_id``.
        """
        clean_email = (email or "").strip().lower()
        if not clean_email or "@" not in clean_email:
            raise ApiError("bad_request", "Invalid email format")
        resolved_name = display_name or clean_email.split("@")[0]

        if invite_token:
            invitation = await self._resolve_pending_invitation(db, invite_token, clean_email)
            await self._set_guc(db, "app.tenant_id", str(invitation.tenant_id))
            tenant = await db.get(Tenant, invitation.tenant_id)
            if tenant is None:
                raise ApiError("tenant_not_found", "The inviting tenant no longer exists")
            if (tenant.status or "ACTIVE").upper() != "ACTIVE":
                raise ApiError("tenant_suspended")
            workspace = await db.get(Workspace, invitation.workspace_id)
            if workspace is None:
                raise ApiError("invitation_invalid", "The invited workspace no longer exists")

            role = normalize_role(invitation.role) or "member"
            # Ownership transfer is a deliberate high-friction flow (Train E).
            # An invitation may not mint a second owner.
            if role == "owner":
                role = "admin"

            user = self._build_user(clean_email, password_hash, resolved_name, tenant.id)
            db.add(user)
            await db.flush()
            await self._set_guc(db, "app.user_id", str(user.id))

            consumed = await db.execute(
                update(WorkspaceInvitation)
                .where(
                    WorkspaceInvitation.id == invitation.id,
                    WorkspaceInvitation.status == "pending",
                )
                .values(status="accepted", accepted_at=datetime.now(UTC))
                .execution_options(synchronize_session=False)
            )
            if consumed.rowcount != 1:
                raise ApiError("invitation_invalid", "Invitation has already been used")

            existing = await db.execute(
                select(WorkspaceUser.id).where(
                    WorkspaceUser.workspace_id == workspace.id,
                    WorkspaceUser.user_id == user.id,
                )
            )
            if existing.scalar_one_or_none() is None:
                db.add(
                    WorkspaceUser(workspace_id=workspace.id, user_id=user.id, role=role)
                )
                await db.flush()

            return SignupProvisioning(
                user=user,
                tenant=tenant,
                workspace=workspace,
                invitation=invitation,
                role=role,
                created_tenant=False,
            )

        tenant = await self._create_personal_tenant(db, clean_email, resolved_name)
        await self._set_guc(db, "app.tenant_id", str(tenant.id))

        user = self._build_user(clean_email, password_hash, resolved_name, tenant.id)
        db.add(user)
        await db.flush()
        await self._set_guc(db, "app.user_id", str(user.id))

        workspace = Workspace(
            user_id=user.id,
            name=f"{resolved_name}'s Workspace",
        )
        db.add(workspace)
        await db.flush()

        db.add(WorkspaceUser(workspace_id=workspace.id, user_id=user.id, role="owner"))
        await db.flush()

        return SignupProvisioning(
            user=user,
            tenant=tenant,
            workspace=workspace,
            invitation=None,
            role="owner",
            created_tenant=True,
        )

    @staticmethod
    def _build_user(
        email: str, password_hash: str, display_name: str, tenant_id: uuid.UUID
    ) -> User:
        return User(
            email=email,
            password_hash=password_hash,
            display_name=display_name,
            tenant_id=tenant_id,
            email_verified=False,
            failed_login_attempts=0,
            locked_until=None,
            mfa_enabled=False,
            consent_version="2026-v1",
            consent_granted_at=datetime.now(UTC),
        )

    async def _create_personal_tenant(
        self, db: AsyncSession, email: str, display_name: str
    ) -> Tenant:
        """Create a personal tenant with a unique slug derived from the domain.

        The slug is checked under the ``app.lookup_slug`` GUC so the SELECT is
        visible to RLS before the row exists. Collisions are retried with a
        fresh suffix; a third collision is a 409 rather than an infinite loop.
        """
        for _ in range(3):
            slug = self._personal_slug(email)
            await self._set_guc(db, "app.lookup_slug", slug)
            existing = await db.execute(select(Tenant.id).where(Tenant.slug == slug))
            if existing.scalar_one_or_none() is None:
                tenant = Tenant(
                    name=display_name,
                    slug=slug,
                    kind="personal",
                    status="ACTIVE",
                    plan="free",
                    settings={},
                )
                db.add(tenant)
                await db.flush()
                return tenant
        raise ApiError(
            "conflict",
            "Could not allocate a unique tenant slug. Retry the signup.",
        )

    @staticmethod
    def _personal_slug(email: str) -> str:
        domain = (email.rsplit("@", 1)[-1] or "").lower()
        base = re.sub(r"[^a-z0-9]+", "-", domain.split(".")[0]).strip("-") or "workspace"
        return f"{base}-{secrets.token_hex(3)}"

    async def _resolve_pending_invitation(
        self, db: AsyncSession, raw_token: str, email: str
    ) -> WorkspaceInvitation:
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        await self._set_guc(db, "app.lookup_token_hash", token_hash)
        invitation = (
            await db.execute(
                select(WorkspaceInvitation).where(
                    WorkspaceInvitation.token_hash == token_hash,
                    WorkspaceInvitation.status == "pending",
                )
            )
        ).scalar_one_or_none()
        if invitation is None:
            raise ApiError("invitation_invalid", "Invitation is invalid or has expired")
        if (invitation.email or "").strip().lower() != email:
            raise ApiError(
                "invitation_email_mismatch",
                "This invitation was issued to a different email address",
            )
        expires_at = invitation.expires_at
        if expires_at is not None and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at is not None and expires_at < datetime.now(UTC):
            raise ApiError("invitation_invalid", "Invitation has expired")
        return invitation

    @staticmethod
    async def _set_guc(db: AsyncSession, name: str, value: str) -> None:
        # ``name`` is always a module constant, never caller input.
        await db.execute(text(f"SELECT set_config('{name}', :value, true)"), {"value": value})


    async def provision_tenant(
        self,
        name: str,
        domain: str,
        admin_email: str,
        db: AsyncSession,
    ) -> dict:
        existing = await db.execute(select(Tenant).where(Tenant.domain == domain))
        if existing.scalar_one_or_none():
            raise ProvisioningError(f"Tenant with domain '{domain}' already exists")

        slug = domain.split(".")[0].lower().replace(" ", "-")
        tenant_id = uuid.uuid4()
        tenant = Tenant(
            id=tenant_id,
            name=name,
            slug=slug,
            domain=domain,
            status="ACTIVE",
            settings={"branding": {}, "policies": {}, "retention": {}},
        )
        db.add(tenant)
        await db.flush()

        self._provisioning_status[str(tenant_id)] = {
            "tenant_created": True,
            "admin_user_created": False,
            "default_workspace_created": False,
        }

        admin_result = await db.execute(select(User).where(User.email == admin_email))
        admin_user = admin_result.scalar_one_or_none()
        if not admin_user:
            admin_user = User(
                email=admin_email,
                display_name=admin_email.split("@")[0],
                tenant_id=tenant_id,
                auth_provider="sso",
                status="ACTIVE",
            )
            db.add(admin_user)
            await db.flush()
            await db.refresh(admin_user)

        self._provisioning_status[str(tenant_id)]["admin_user_created"] = True

        workspace = Workspace(
            user_id=admin_user.id,
            name=f"{name} Workspace",
            description=f"Default workspace for {name}",
        )
        db.add(workspace)
        await db.flush()

        workspace_user = WorkspaceUser(
            workspace_id=workspace.id,
            user_id=admin_user.id,
            role="admin",
        )
        db.add(workspace_user)

        self._provisioning_status[str(tenant_id)]["default_workspace_created"] = True
        self._provisioning_status[str(tenant_id)]["completed"] = True
        self._provisioning_status[str(tenant_id)]["completed_at"] = datetime.now(UTC).isoformat()

        return {
            "tenant_id": str(tenant_id),
            "slug": slug,
            "admin_user_id": str(admin_user.id),
            "workspace_id": str(workspace.id),
        }

    async def deprovision_tenant(self, tenant_id: str, db: AsyncSession) -> dict:
        result = await db.execute(select(Tenant).where(Tenant.id == uuid.UUID(tenant_id)))
        tenant = result.scalar_one_or_none()
        if not tenant:
            raise ProvisioningError(f"Tenant '{tenant_id}' not found")

        await db.execute(
            update(Tenant).where(Tenant.id == uuid.UUID(tenant_id)).values(status="DEPROVISIONED")
        )
        await db.execute(
            update(User).where(User.tenant_id == uuid.UUID(tenant_id)).values(status="SUSPENDED")
        )

        # TODO: Schedule async data cleanup job for tenant data
        return {
            "tenant_id": tenant_id,
            "status": "DEPROVISIONED",
            "message": "Tenant deprovisioned. Data cleanup scheduled.",
        }

    async def get_provisioning_status(self, tenant_id: str) -> dict:
        status = self._provisioning_status.get(tenant_id, {})
        if not status:
            return {"tenant_id": tenant_id, "status": "unknown", "steps": {}}
        return {"tenant_id": tenant_id, **status}


tenant_provisioner = TenantProvisioner()
