"""Tenant-scoped workspace invitations (A2).

Replaces the old ``POST /workspaces/{id}/invites`` behaviour, which resolved an
account by global email, inserted a ``workspace_users`` row without a tenant
check, swallowed every exception and always returned ``201 {"status":
"invited"}``. This service records a durable invitation, sends the email, and
makes acceptance the only path that creates a membership.

Invariants
----------
* The raw token is never stored or logged. Only its SHA-256 hash is persisted.
* One live (``pending``) invitation per ``(workspace, email)``; a partial unique
  index enforces it and the service maps the conflict to 409.
* Creation is tenant-scoped: the workspace owner must belong to the caller's
  tenant. A workspace in another tenant is reported as 404, never 403, so the
  endpoint cannot be used to probe for foreign workspace ids.
* Acceptance is single-use (conditional UPDATE, rowcount must be 1), time
  bounded, addressed to one email, and same-tenant by default. Cross-tenant
  acceptance is denied; a cross-tenant user must sign up through the invitation
  token instead, which provisions them in the inviting tenant.
* Delivery failure is a recorded invitation with ``delivery: pending`` — never
  a fake success. The caller gets 202 either way.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..errors import ApiError
from ..models.schema import User, Workspace, WorkspaceInvitation, WorkspaceUser
from ..roles import normalize_role

INVITATION_TTL = timedelta(days=7)

#: Roles an invitation may confer. Ownership transfer is a separate,
#: high-friction flow (Train E) and may not be minted by an invite.
INVITABLE_ROLES = frozenset({"admin", "editor", "member", "viewer"})


class WorkspaceInvitationService:
    async def create_invitation(
        self,
        db: AsyncSession,
        *,
        workspace_id: str,
        tenant_id: str | None,
        caller_id: str,
        email: str,
        role: str,
    ) -> tuple[WorkspaceInvitation, str, str]:
        """Record an invitation and attempt delivery.

        Returns ``(invitation, raw_token, delivery)`` where ``delivery`` is
        ``"sent"`` only when a provider accepted the message. ``"pending"``
        means the row is durable but the email was simulated or failed.
        """
        clean_email = (email or "").strip().lower()
        if "@" not in clean_email:
            raise ApiError("bad_request", "Invalid email address")

        normalized = normalize_role(role)
        if normalized not in INVITABLE_ROLES:
            raise ApiError(
                "invalid_role",
                "Invitations may assign admin, editor, member or viewer",
            )

        ws_uuid = self._uuid_or_404(workspace_id, "Workspace not found")
        workspace = await db.get(Workspace, ws_uuid)
        if workspace is None:
            raise ApiError("not_found", "Workspace not found")

        owner_tenant = await self.workspace_tenant_id(db, ws_uuid)
        if tenant_id is None or str(owner_tenant) != str(tenant_id):
            # Deliberately 404: a 403 would confirm the workspace exists.
            raise ApiError("not_found", "Workspace not found")

        now = datetime.now(UTC)

        # Expire a stale pending row before the duplicate check so a re-invite
        # after expiry succeeds without manual cleanup.
        await db.execute(
            update(WorkspaceInvitation)
            .where(
                WorkspaceInvitation.workspace_id == ws_uuid,
                WorkspaceInvitation.email == clean_email,
                WorkspaceInvitation.status == "pending",
                WorkspaceInvitation.expires_at < now,
            )
            .values(status="expired")
            .execution_options(synchronize_session=False)
        )

        target = (
            await db.execute(select(User).where(func.lower(User.email) == clean_email))
        ).scalar_one_or_none()
        if target is not None:
            existing_member = (
                await db.execute(
                    select(WorkspaceUser.id).where(
                        WorkspaceUser.workspace_id == ws_uuid,
                        WorkspaceUser.user_id == target.id,
                    )
                )
            ).scalar_one_or_none()
            if existing_member is not None:
                raise ApiError(
                    "already_member",
                    "That account is already a member of this workspace",
                    details={"user_id": str(target.id)},
                )

        pending = (
            await db.execute(
                select(WorkspaceInvitation).where(
                    WorkspaceInvitation.workspace_id == ws_uuid,
                    WorkspaceInvitation.email == clean_email,
                    WorkspaceInvitation.status == "pending",
                )
            )
        ).scalar_one_or_none()
        if pending is not None:
            raise ApiError(
                "invitation_already_pending",
                "An invitation is already pending for that address",
                details={
                    "invitation_id": str(pending.id),
                    "expires_at": pending.expires_at.isoformat() if pending.expires_at else None,
                },
            )

        raw_token = secrets.token_urlsafe(32)
        invitation = WorkspaceInvitation(
            workspace_id=ws_uuid,
            tenant_id=uuid.UUID(str(tenant_id)),
            email=clean_email,
            role=normalized,
            token_hash=hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
            invited_by=uuid.UUID(str(caller_id)) if caller_id else None,
            status="pending",
            expires_at=now + INVITATION_TTL,
        )
        db.add(invitation)
        try:
            await db.commit()
        except IntegrityError:
            # The partial unique index is the concurrency guard. Two admins
            # inviting the same address at once: one wins, the other gets 409.
            await db.rollback()
            raise ApiError(
                "invitation_already_pending",
                "An invitation is already pending for that address",
            )
        await db.refresh(invitation)

        delivery = await self._deliver(db, invitation, workspace, caller_id, raw_token)

        try:
            from .audit_service import audit_service

            await audit_service.record_event(
                actor_id=str(caller_id),
                action="workspace.invitation_created",
                resource="workspace_invitation",
                resource_id=str(invitation.id),
                tenant_id=str(tenant_id),
                metadata={
                    "workspace_id": str(ws_uuid),
                    "email": clean_email,
                    "role": normalized,
                    "delivery": delivery,
                },
                db=db,
            )
        except Exception:
            pass

        return invitation, raw_token, delivery

    async def accept_invitation(
        self, db: AsyncSession, *, token: str, user_id: str
    ) -> dict:
        invitation, user = await self._load_for_recipient(db, token=token, user_id=user_id)

        now = datetime.now(UTC)
        expires_at = self._aware(invitation.expires_at)
        if expires_at is not None and expires_at < now:
            invitation.status = "expired"
            await db.commit()
            raise ApiError("invitation_invalid", "Invitation has expired")

        if str(user.tenant_id) != str(invitation.tenant_id):
            raise ApiError(
                "invitation_tenant_mismatch",
                "This invitation belongs to a different tenant. Sign up through the invitation link instead.",
            )

        consumed = await db.execute(
            update(WorkspaceInvitation)
            .where(
                WorkspaceInvitation.id == invitation.id,
                WorkspaceInvitation.status == "pending",
            )
            .values(status="accepted", accepted_at=now)
            .execution_options(synchronize_session=False)
        )
        if consumed.rowcount != 1:
            await db.rollback()
            raise ApiError("invitation_invalid", "Invitation has already been used")

        await self._set_guc(db, "app.tenant_id", str(invitation.tenant_id))
        await self._set_guc(db, "app.user_id", str(user.id))

        role = normalize_role(invitation.role) or "member"
        if role == "owner":
            role = "admin"
        existing = (
            await db.execute(
                select(WorkspaceUser.id).where(
                    WorkspaceUser.workspace_id == invitation.workspace_id,
                    WorkspaceUser.user_id == user.id,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(
                WorkspaceUser(
                    workspace_id=invitation.workspace_id,
                    user_id=user.id,
                    role=role,
                )
            )
        await db.commit()

        try:
            from .audit_service import audit_service

            await audit_service.record_event(
                actor_id=str(user.id),
                action="workspace.invitation_accepted",
                resource="workspace_invitation",
                resource_id=str(invitation.id),
                tenant_id=str(invitation.tenant_id),
                metadata={"workspace_id": str(invitation.workspace_id), "role": role},
                db=db,
            )
        except Exception:
            pass

        return {
            "status": "accepted",
            "workspace_id": str(invitation.workspace_id),
            "tenant_id": str(invitation.tenant_id),
            "role": role,
        }

    async def decline_invitation(
        self, db: AsyncSession, *, token: str, user_id: str
    ) -> dict:
        invitation, user = await self._load_for_recipient(db, token=token, user_id=user_id)

        expires_at = self._aware(invitation.expires_at)
        if expires_at is not None and expires_at < datetime.now(UTC):
            invitation.status = "expired"
            await db.commit()
            raise ApiError("invitation_invalid", "Invitation has expired")

        if str(user.tenant_id) != str(invitation.tenant_id):
            raise ApiError(
                "invitation_tenant_mismatch",
                "This invitation belongs to a different tenant",
            )

        declined = await db.execute(
            update(WorkspaceInvitation)
            .where(
                WorkspaceInvitation.id == invitation.id,
                WorkspaceInvitation.status == "pending",
            )
            .values(status="declined", accepted_at=None)
            .execution_options(synchronize_session=False)
        )
        if declined.rowcount != 1:
            await db.rollback()
            raise ApiError("invitation_invalid", "Invitation is no longer pending")
        await db.commit()

        try:
            from .audit_service import audit_service

            await audit_service.record_event(
                actor_id=str(user.id),
                action="workspace.invitation_declined",
                resource="workspace_invitation",
                resource_id=str(invitation.id),
                tenant_id=str(invitation.tenant_id),
                metadata={"workspace_id": str(invitation.workspace_id)},
                db=db,
            )
        except Exception:
            pass

        return {"status": "declined", "workspace_id": str(invitation.workspace_id)}

    async def revoke_invitation(
        self,
        db: AsyncSession,
        *,
        workspace_id: str,
        invitation_id: str,
        tenant_id: str | None,
        caller_id: str,
    ) -> dict:
        ws_uuid = self._uuid_or_404(workspace_id, "Workspace not found")
        inv_uuid = self._uuid_or_404(invitation_id, "Invitation not found")
        owner_tenant = await self.workspace_tenant_id(db, ws_uuid)
        if tenant_id is None or str(owner_tenant) != str(tenant_id):
            raise ApiError("not_found", "Invitation not found")

        invitation = await db.get(WorkspaceInvitation, inv_uuid)
        if invitation is None or invitation.workspace_id != ws_uuid:
            raise ApiError("invitation_not_found", "Invitation not found")
        if invitation.status != "pending":
            raise ApiError("invitation_invalid", "Only a pending invitation can be revoked")

        invitation.status = "revoked"
        await db.commit()

        try:
            from .audit_service import audit_service

            await audit_service.record_event(
                actor_id=str(caller_id),
                action="workspace.invitation_revoked",
                resource="workspace_invitation",
                resource_id=str(invitation.id),
                tenant_id=str(tenant_id),
                metadata={"workspace_id": str(ws_uuid)},
                db=db,
            )
        except Exception:
            pass

        return {"status": "revoked", "id": str(invitation.id)}

    async def list_invitations(
        self, db: AsyncSession, *, workspace_id: str, tenant_id: str | None
    ) -> list[dict]:
        ws_uuid = self._uuid_or_404(workspace_id, "Workspace not found")
        owner_tenant = await self.workspace_tenant_id(db, ws_uuid)
        if tenant_id is None or str(owner_tenant) != str(tenant_id):
            raise ApiError("not_found", "Workspace not found")

        rows = (
            await db.execute(
                select(WorkspaceInvitation)
                .where(WorkspaceInvitation.workspace_id == ws_uuid)
                .order_by(WorkspaceInvitation.created_at.desc())
                .limit(200)
            )
        ).scalars()
        return [
            {
                "id": str(inv.id),
                "email": inv.email,
                "role": inv.role,
                "status": inv.status,
                "expires_at": inv.expires_at.isoformat() if inv.expires_at else None,
                "accepted_at": inv.accepted_at.isoformat() if inv.accepted_at else None,
                "created_at": inv.created_at.isoformat() if inv.created_at else None,
            }
            for inv in rows
        ]

    async def workspace_tenant_id(
        self, db: AsyncSession, workspace_id: uuid.UUID
    ) -> uuid.UUID | None:
        """Resolve the tenant through the workspace owner (``Workspace`` has no
        ``tenant_id`` column; ownership is the authoritative link)."""
        owner_id = (
            await db.execute(select(Workspace.user_id).where(Workspace.id == workspace_id))
        ).scalar_one_or_none()
        if owner_id is None:
            return None
        return (
            await db.execute(select(User.tenant_id).where(User.id == owner_id))
        ).scalar_one_or_none()

    async def _load_for_recipient(
        self, db: AsyncSession, *, token: str, user_id: str
    ) -> tuple[WorkspaceInvitation, User]:
        token_hash = hashlib.sha256((token or "").encode("utf-8")).hexdigest()
        # RLS (PostgreSQL): the token-hash scope unlocks exactly this row before
        # the caller's tenant is known.
        await self._set_guc(db, "app.lookup_token_hash", token_hash)

        invitation = (
            await db.execute(
                select(WorkspaceInvitation).where(
                    WorkspaceInvitation.token_hash == token_hash
                )
            )
        ).scalar_one_or_none()
        if invitation is None:
            # 400, not 404: the token is a bearer credential, and an unknown
            # token is indistinguishable from an expired or consumed one.
            raise ApiError("invitation_invalid", "Invitation is invalid or has expired")
        if invitation.status != "pending":
            raise ApiError("invitation_invalid", "Invitation is no longer pending")

        user = await db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            raise ApiError("unauthorized", "User not found")
        if (user.email or "").strip().lower() != (invitation.email or "").strip().lower():
            raise ApiError(
                "invitation_email_mismatch",
                "This invitation was issued to a different email address",
            )
        return invitation, user

    async def _deliver(
        self,
        db: AsyncSession,
        invitation: WorkspaceInvitation,
        workspace: Workspace,
        caller_id: str,
        raw_token: str,
    ) -> str:
        frontend_url = os.environ.get("FRONTEND_URL", "http://localhost:3000").rstrip("/")
        # A workspace invitation is NOT an organization invitation. The web
        # app has a separate `/invite/{token}` page that accepts ORGANIZATION
        # invitations (POST /organizations/invitations/{token}/accept), so a
        # workspace token sent to that path is rejected by the only endpoint
        # it reaches. The workspace path has its own page and its own
        # endpoint.
        invite_url = f"{frontend_url}/invite-workspace/{raw_token}"

        inviter = await db.get(User, uuid.UUID(str(caller_id))) if caller_id else None
        inviter_name = (inviter.display_name if inviter else None) or "A workspace administrator"

        try:
            from .email_service import email_service

            result = await email_service.send_workspace_invitation(
                to_email=invitation.email,
                workspace_name=workspace.name,
                inviter_name=inviter_name,
                invite_url=invite_url,
                role=invitation.role,
                expires_days=INVITATION_TTL.days,
            )
            if result.get("success") and not result.get("simulated"):
                return "sent"
        except Exception:
            pass
        return "pending"

    @staticmethod
    def _uuid_or_404(value: str, message: str) -> uuid.UUID:
        try:
            return uuid.UUID(str(value))
        except (TypeError, ValueError):
            raise ApiError("not_found", message)

    @staticmethod
    def _aware(value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value

    @staticmethod
    async def _set_guc(db: AsyncSession, name: str, value: str) -> None:
        from sqlalchemy import text

        await db.execute(text(f"SELECT set_config('{name}', :value, true)"), {"value": value})


workspace_invitation_service = WorkspaceInvitationService()
