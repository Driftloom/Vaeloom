import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base
from ..services.encryption import EncryptedString


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(String(1000))
    auth_provider: Mapped[str] = mapped_column(String(50), default="email")
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    preferences: Mapped[dict] = mapped_column(JSON, default=dict)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"))
    consent_version: Mapped[str | None] = mapped_column(String(20))
    consent_granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bio: Mapped[str | None] = mapped_column(Text)
    headline: Mapped[str | None] = mapped_column(String(255))
    location: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(50))
    social_links: Mapped[dict] = mapped_column(JSON, default=dict)
    job_title: Mapped[str | None] = mapped_column(String(255))
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    mfa_secret: Mapped[str | None] = mapped_column(EncryptedString, nullable=True)
    mfa_recovery_codes: Mapped[dict | None] = mapped_column(JSON, default=dict)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    tenant: Mapped["Tenant | None"] = relationship("Tenant", back_populates="users")
    sessions: Mapped[list["AuthSession"]] = relationship("AuthSession", back_populates="user", cascade="all, delete-orphan")
    workspaces: Mapped[list["Workspace"]] = relationship("Workspace", back_populates="owner", cascade="all, delete-orphan")
    workspace_users: Mapped[list["WorkspaceUser"]] = relationship("WorkspaceUser", back_populates="user", cascade="all, delete-orphan")
    email_verification_tokens: Mapped[list["EmailVerificationToken"]] = relationship("EmailVerificationToken", back_populates="user", cascade="all, delete-orphan")
    password_reset_tokens: Mapped[list["PasswordResetToken"]] = relationship("PasswordResetToken", back_populates="user", cascade="all, delete-orphan")
    onboarding_state: Mapped["OnboardingState | None"] = relationship("OnboardingState", back_populates="user", uselist=False, cascade="all, delete-orphan")
    memories: Mapped[list["Memory"]] = relationship("Memory", back_populates="user", cascade="all, delete-orphan")
    scale_memories: Mapped[list["ScaleMemoryNode"]] = relationship("ScaleMemoryNode", back_populates="user", cascade="all, delete-orphan")
    sovereign_identity: Mapped["SovereignIdentity | None"] = relationship("SovereignIdentity", back_populates="user", uselist=False, cascade="all, delete-orphan")
    verifiable_credentials: Mapped[list["VerifiableCredential"]] = relationship("VerifiableCredential", back_populates="user", cascade="all, delete-orphan")
    crdt_deltas: Mapped[list["CrdtSyncDelta"]] = relationship("CrdtSyncDelta", back_populates="user", cascade="all, delete-orphan")
    proactive_proposals: Mapped[list["ProactiveProposal"]] = relationship("ProactiveProposal", back_populates="user", cascade="all, delete-orphan")
    agents: Mapped[list["Agent"]] = relationship("Agent", back_populates="user", cascade="all, delete-orphan")


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    domain: Mapped[str | None] = mapped_column(String(500))
    #: ``personal`` for a tenant provisioned by signup, ``organization`` for
    #: every pre-existing tenant (the shared ``default`` tenant included).
    #: Used by the provisioning report; never by an authorization decision.
    kind: Mapped[str] = mapped_column(String(20), default="organization")
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    #: NULL means no domain has been proven for this tenant. JIT SSO refuses to
    #: place a new identity in a tenant whose domain is not verified.
    domain_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    isolation: Mapped[str] = mapped_column(String(50), default="pooled")
    plan: Mapped[str] = mapped_column(String(50), default="free")
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    limits: Mapped[dict] = mapped_column(JSON, default=dict)
    features: Mapped[list[str]] = mapped_column(ARRAY(String(255)), default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    users: Mapped[list["User"]] = relationship("User", back_populates="tenant")
    scim_tokens: Mapped[list["TenantScimToken"]] = relationship("TenantScimToken", back_populates="tenant", cascade="all, delete-orphan")


class TenantScimToken(Base):
    __tablename__ = "tenant_scim_tokens"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), default="SCIM Token")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)

    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="scim_tokens")


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(50), default="email")
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    token: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    refresh_token: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    # AUTH-REV-01 (0037): per-token id for targeted shared revocation.
    jti: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_activity: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    device_info: Mapped[dict | None] = mapped_column(JSON)
    ip_address: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(500))
    family_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["User"] = relationship("User", back_populates="sessions")


class EmailVerificationToken(Base):
    __tablename__ = "email_verification_tokens"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["User"] = relationship("User", back_populates="email_verification_tokens")


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["User"] = relationship("User", back_populates="password_reset_tokens")


class OnboardingState(Base):
    __tablename__ = "onboarding_states"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True)
    current_step: Mapped[str] = mapped_column(String(50), default="PROFILE")
    completed_steps: Mapped[list] = mapped_column(JSON, default=list)
    is_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    step_data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user: Mapped["User"] = relationship("User", back_populates="onboarding_state")


class RevokedUserCutoff(Base):
    """AUTH-REV-01 (0037): server-side revoke-all watermark per user.

    Any access token with iat strictly below cutoff_unix is revoked.
    Shared across workers via DB (+ Redis mirror); replaces the old
    process-local _revoked_users_before dict.
    """

    __tablename__ = "revoked_user_cutoffs"

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    cutoff_unix: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(20), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    permissions: Mapped[list] = mapped_column(JSON, default=list)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rotated_from: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    consent_version: Mapped[str | None] = mapped_column(String(20))
    consent_granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    owner: Mapped["User"] = relationship("User", back_populates="workspaces")
    members: Mapped[list["WorkspaceUser"]] = relationship("WorkspaceUser", back_populates="workspace", cascade="all, delete-orphan")
    documents: Mapped[list["Document"]] = relationship("Document", back_populates="workspace", cascade="all, delete-orphan")
    memories: Mapped[list["Memory"]] = relationship("Memory", back_populates="workspace", cascade="all, delete-orphan")
    scale_memories: Mapped[list["ScaleMemoryNode"]] = relationship("ScaleMemoryNode", back_populates="workspace", cascade="all, delete-orphan")
    memory_records: Mapped[list["MemoryRecord"]] = relationship("MemoryRecord", back_populates="workspace", cascade="all, delete-orphan")
    entities: Mapped[list["Entity"]] = relationship("Entity", back_populates="workspace", cascade="all, delete-orphan")
    resumes: Mapped[list["Resume"]] = relationship("Resume", back_populates="workspace", cascade="all, delete-orphan")
    resume_sources: Mapped[list["ResumeSource"]] = relationship("ResumeSource", back_populates="workspace", cascade="all, delete-orphan")
    applications: Mapped[list["Application"]] = relationship("Application", back_populates="workspace", cascade="all, delete-orphan")
    schedule_events: Mapped[list["ScheduleEvent"]] = relationship("ScheduleEvent", back_populates="workspace", cascade="all, delete-orphan")
    agent_actions: Mapped[list["AgentAction"]] = relationship("AgentAction", back_populates="workspace", cascade="all, delete-orphan")
    permissions: Mapped[list["Permission"]] = relationship("Permission", back_populates="workspace", cascade="all, delete-orphan")
    connectors: Mapped[list["Connector"]] = relationship("Connector", back_populates="workspace", cascade="all, delete-orphan")
    verifiable_credentials: Mapped[list["VerifiableCredential"]] = relationship("VerifiableCredential", back_populates="workspace", cascade="all, delete-orphan")
    crdt_deltas: Mapped[list["CrdtSyncDelta"]] = relationship("CrdtSyncDelta", back_populates="workspace", cascade="all, delete-orphan")
    proactive_proposals: Mapped[list["ProactiveProposal"]] = relationship("ProactiveProposal", back_populates="workspace", cascade="all, delete-orphan")
    agents: Mapped[list["Agent"]] = relationship("Agent", back_populates="workspace", cascade="all, delete-orphan")
    folders: Mapped[list["Folder"]] = relationship("Folder", back_populates="workspace", cascade="all, delete-orphan")
    capabilities: Mapped[list["WorkspaceCapability"]] = relationship("WorkspaceCapability", back_populates="workspace", cascade="all, delete-orphan")
    conversations: Mapped[list["Conversation"]] = relationship("Conversation", back_populates="workspace", cascade="all, delete-orphan")

    __table_args__ = (Index("idx_workspaces_user_id", "user_id"),)


class WorkspaceUser(Base):
    __tablename__ = "workspace_users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="member")
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="members")
    user: Mapped["User"] = relationship("User", back_populates="workspace_users")

    __table_args__ = (UniqueConstraint("workspace_id", "user_id"),)


class WorkspaceInvitation(Base):
    """Pending workspace invitation (A2).

    The raw token is never stored. ``token_hash`` is SHA-256 of the bearer
    value that is sent by email; acceptance looks the row up by that hash.
    ``tenant_id`` is carried explicitly (rather than resolved through the
    workspace owner) so the RLS policy and the service layer can reject a
    cross-tenant invitation without a second join.
    """

    __tablename__ = "workspace_invitations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="member")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), default="pending")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    workspace: Mapped["Workspace"] = relationship("Workspace")
    tenant: Mapped["Tenant"] = relationship("Tenant")

    __table_args__ = (
        Index("idx_workspace_invitations_workspace", "workspace_id"),
        Index("idx_workspace_invitations_tenant", "tenant_id"),
        Index("idx_workspace_invitations_email", "email"),
        Index("idx_workspace_invitations_token", "token_hash"),
        # One live invitation per (workspace, address). Expired/revoked rows do
        # not block a re-invite because the predicate only covers ``pending``.
        Index(
            "uq_workspace_invitations_pending",
            "workspace_id",
            "email",
            unique=True,
            postgresql_where=text("status = 'pending'"),
            sqlite_where=text("status = 'pending'"),
        ),
    )


class SamlRequestCache(Base):
    """One-time SAML AuthnRequest registry (A3).

    The SP issues a request id on ``/saml/login`` and requires the IdP to echo
    it in ``InResponseTo``. The row is consumed atomically on the callback, so a
    captured response cannot be replayed. ``relay_state`` is stored server-side
    rather than trusted from the callback.

    RLS is keyed on ``app.lookup_saml_request_id`` (migration 0074): the
    pre-auth callback has no tenant context, and the request id is the only
    scope it legitimately has.
    """

    __tablename__ = "saml_request_cache"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True
    )
    relay_state: Mapped[str | None] = mapped_column(String(2048))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("idx_saml_request_cache_request", "request_id"),
        Index("idx_saml_request_cache_expires", "expires_at"),
    )


class Connector(Base):
    __tablename__ = "connectors"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    scopes: Mapped[list[str] | None] = mapped_column(ARRAY(String(255)))
    status: Mapped[str] = mapped_column(String(20), default="DISCONNECTED")
    token_ref: Mapped[str | None] = mapped_column(String(1000))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    oauth_scopes: Mapped[dict | None] = mapped_column(JSON)
    refresh_token_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    config_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    config_history: Mapped[list | None] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="connectors")
    documents: Mapped[list["Document"]] = relationship("Document", back_populates="connector")
    webhooks: Mapped[list["Webhook"]] = relationship("Webhook", back_populates="connector")

    __table_args__ = (
        Index("idx_connectors_workspace_id", "workspace_id"),
        UniqueConstraint("workspace_id", "name", name="uq_connectors_workspace_name"),
    )


class WorkspaceCapability(Base):
    __tablename__ = "workspace_capabilities"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)  # skill, connector, mcp, plugin, tool, agent
    description: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[str] = mapped_column(String(50), default="1.0.0")
    status: Mapped[str] = mapped_column(String(50), default="ACTIVE")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    author: Mapped[str] = mapped_column(String(255), default="Workspace Member")
    type: Mapped[str] = mapped_column(String(50), default="custom")
    runtime: Mapped[str] = mapped_column(String(50), default="system")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    usage_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    installed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="capabilities")

    __table_args__ = (
        Index("idx_capabilities_workspace_id", "workspace_id"),
        Index("idx_capabilities_workspace_category", "workspace_id", "category"),
        UniqueConstraint("workspace_id", "name", "category", name="uq_capabilities_workspace_name_category"),
    )



class Folder(Base):
    __tablename__ = "folders"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("folders.id", ondelete="CASCADE"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="folders")
    parent: Mapped["Folder | None"] = relationship("Folder", remote_side=[id], back_populates="children")
    children: Mapped[list["Folder"]] = relationship("Folder", back_populates="parent", cascade="all, delete-orphan")
    documents: Mapped[list["Document"]] = relationship("Document", back_populates="folder")

    __table_args__ = (
        Index("idx_folders_workspace_id", "workspace_id"),
        Index("idx_folders_workspace_parent", "workspace_id", "parent_id"),
    )


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    folder_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("folders.id", ondelete="SET NULL"), nullable=True)
    source_connector_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("connectors.id"))
    path: Mapped[str] = mapped_column(String(1000), nullable=False)
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    raw_storage_key: Mapped[str | None] = mapped_column(String(1000))
    content: Mapped[bytes | None] = mapped_column(LargeBinary)
    summary: Mapped[str | None] = mapped_column(Text)
    retention_policy: Mapped[str] = mapped_column(String(50), default="user_driven")
    status: Mapped[str] = mapped_column(String(50), default="ACTIVE", server_default="ACTIVE")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    detected_mime_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    scan_status: Mapped[str] = mapped_column(String(50), default="CLEAN", server_default="CLEAN")
    scan_result: Mapped[str | None] = mapped_column(String(255), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="documents")
    folder: Mapped["Folder | None"] = relationship("Folder", back_populates="documents")
    connector: Mapped["Connector | None"] = relationship("Connector", back_populates="documents")
    versions: Mapped[list["DocumentVersion"]] = relationship("DocumentVersion", back_populates="document", cascade="all, delete-orphan")
    actions: Mapped[list["DocumentAction"]] = relationship("DocumentAction", back_populates="document", cascade="all, delete-orphan")
    shares: Mapped[list["DocumentShare"]] = relationship("DocumentShare", back_populates="document", cascade="all, delete-orphan")
    memory_records: Mapped[list["MemoryRecord"]] = relationship("MemoryRecord", back_populates="source_document")

    __table_args__ = (
        Index("idx_documents_workspace_id", "workspace_id"),
        Index("idx_documents_source_connector_id", "source_connector_id"),
        Index("idx_documents_folder_id", "folder_id"),
        Index("idx_documents_workspace_status", "workspace_id", "status"),
    )


class DocumentVersion(Base):
    __tablename__ = "document_versions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(1000), nullable=False)
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    checksum: Mapped[str | None] = mapped_column(String(256))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    document: Mapped["Document"] = relationship("Document", back_populates="versions")

    __table_args__ = (UniqueConstraint("document_id", "version_number"),)


class DocumentAction(Base):
    __tablename__ = "document_actions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    action_type: Mapped[str] = mapped_column(String(50), nullable=False)
    old_path: Mapped[str | None] = mapped_column(String(1000))
    new_path: Mapped[str | None] = mapped_column(String(1000))
    old_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    new_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    document: Mapped["Document"] = relationship("Document", back_populates="actions")

    __table_args__ = (
        Index("idx_document_actions_document", "document_id", "created_at"),
        Index("idx_document_actions_workspace", "workspace_id", "created_at"),
        Index("idx_document_actions_actor", "actor_id"),
    )


class DocumentShare(Base):
    __tablename__ = "document_shares"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    source_workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    target_workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    permission: Mapped[str] = mapped_column(String(50), default="read", server_default="read")
    granted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    document: Mapped["Document"] = relationship("Document", back_populates="shares")

    __table_args__ = (
        Index("idx_document_shares_doc", "document_id"),
        Index("idx_document_shares_target", "target_workspace_id", "document_id"),
    )



class Memory(Base):
    __tablename__ = "memories"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    domain: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="PROCESSING")
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str | None] = mapped_column(EncryptedString)
    content_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    size: Mapped[int] = mapped_column(Integer, default=0)
    embedding = Column(Vector(1536))
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(255)), default=list)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id"))
    source_type: Mapped[str | None] = mapped_column(String(100))
    source_uri: Mapped[str | None] = mapped_column(String(1000))
    source_label: Mapped[str | None] = mapped_column(String(255))
    connector_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    vector_id: Mapped[str | None] = mapped_column(String(255))
    graph_node_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("memories.id"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    # Which domain pack legalised this row's type (migration 0068). Nullable so the
    # column is additive on a hot table; 0068 backfills every existing row to the
    # career pack, so in practice a populated table has these set.
    type_pack_slug: Mapped[str | None] = mapped_column(String(64))
    type_pack_version: Mapped[int | None] = mapped_column(Integer)

    user: Mapped["User | None"] = relationship("User", back_populates="memories")
    workspace: Mapped["Workspace | None"] = relationship("Workspace", back_populates="memories")
    supersedes: Mapped["Memory | None"] = relationship(
        "Memory",
        foreign_keys=[supersedes_id],
        remote_side="Memory.id",
        back_populates="superseded_by",
    )
    superseded_by: Mapped["Memory | None"] = relationship(
        "Memory",
        foreign_keys=[supersedes_id],
        back_populates="supersedes",
    )

    __table_args__ = (
        Index("idx_memories_tenant_type", "tenant_id", "type"),
        Index("idx_memories_tenant_status", "tenant_id", "status"),
        Index("idx_memories_tenant_domain", "tenant_id", "domain"),
        Index("idx_memories_workspace_id", "workspace_id"),
    )


class MemoryTaxonomyLedger(Base):
    """Append-only provenance for every memory-type remap (migration 0027).

    The table itself is created by migration 0027 (PostgreSQL-only DDL); this ORM
    mapping exists so the ledger is reachable through the normal session instead
    of raw SQL. Rows are written by ``memory_service._record_taxonomy_change``.

    Note: the table carries no tenant_id/workspace_id column, so its RLS policy is
    the service-role policy set in migration 0053. It stores only ids, type names,
    and a checksum -- never memory content.
    """

    __tablename__ = "memory_taxonomy_ledger"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    memory_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    from_type: Mapped[str] = mapped_column(String(50), nullable=False)
    to_type: Mapped[str] = mapped_column(String(50), nullable=False)
    taxonomy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    migration_wave: Mapped[str] = mapped_column(String(50), default="CONT-P12")
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    # Which domain pack revision authorised this remap (migration 0068), as
    # {"type_pack_slug": ..., "type_pack_version": ...}. Without it the ledger
    # records *that* a type changed but not *what made it legal*, which is the
    # one fact that stops being recoverable once a pack is re-versioned.
    #
    # The attribute is `metadata_` because `metadata` is reserved on a
    # declarative class (`Base.metadata` is the MetaData); the database column
    # is `metadata`, matching `Memory.metadata_`. Nullable, so rows written
    # before 0068 carry no pack reference rather than a fabricated one.
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("idx_taxonomy_ledger_memory", "memory_id"),)


class MemoryTypePack(Base):
    """A named, versioned set of legal memory types (migration 0068).

    This table replaces the hard-coded taxonomy that 0027 froze into a CHECK
    constraint on ``memories``. ``services.memory_type_packs`` reads it through
    the normal session: ``validate_memory_type`` answers "is this type legal, and
    under which pack", and the caller stamps ``Memory.type_pack_slug`` /
    ``type_pack_version`` with the answer so a row remains attributable after the
    pack it was written under has since been edited.

    ``slug`` is UNIQUE and is the pack's identity. ``version`` is bumped in place
    rather than by inserting a second row per slug, so "the active pack" is a
    single row and ``is_active`` is a switch, not a set.

    ``types`` is an ordered list, and the order is part of the contract: it is the
    order declared in ``schemas/memory.MemoryType`` and reproduced by the seed in
    0068. The ORM column type matches ``Memory.metadata_``; the database column is
    JSONB (see 0068). Both serialize a ``list[str]`` identically, so the SQLite
    suite -- which builds this table from ``Base.metadata`` -- exercises the same
    shape the migration creates on PostgreSQL.

    The table holds platform configuration, not tenant data: there is no
    ``tenant_id``/``workspace_id`` column to scope on, so its RLS policy is the
    service-role policy from 0053, exactly as ``memory_taxonomy_ledger`` is.
    """

    __tablename__ = "memory_type_packs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    types: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RankingWeightProfile(Base):
    """Learned per-user ranking weights (migration 0067).

    Read by ``services.ranking_weights.effective_weights``, which selects exactly
    the four weight columns by name from the ``ranking_weight_profiles`` table
    using a raw ``text()`` statement. Both the table name and those four column
    names are therefore a contract with that module, not free choices: a rename
    raises inside the lookup, the raise is swallowed, and every caller silently
    falls back to env/default weights.

    ``tenant_id`` is stored but deliberately **not** read by that lookup, so
    isolation is the RLS policy's job alone -- see the policy in migration 0067.

    The weight columns are ``NUMERIC(5,4)`` on the database (weights are ratios,
    and fixed scale avoids float drift in stored comparisons). ``asdecimal=False``
    is a Python-side result flag only -- it makes the ORM hand back ``float`` so
    the ``Mapped[float]`` annotation is truthful, and it does not affect the DDL.
    ``NUMERIC(5,4)`` alone is not a bound -- it reaches 9.9999 -- so migration
    0067 adds ``CHECK (... BETWEEN 0 AND 1)`` per weight column. Those are
    database-side constraints and are deliberately not mirrored here; this ORM
    mapping is also what the SQLite test suite builds its table from, where a
    mirrored CHECK would test the ORM rather than the migration.

    ``sample_size`` is the observation count behind these weights. It is stored
    and never read by the resolver; it exists so a learner can refuse to trust a
    profile fitted from too few signals rather than acting on noise.
    """

    __tablename__ = "ranking_weight_profiles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    relevance: Mapped[float] = mapped_column(Numeric(5, 4, asdecimal=False), nullable=False, server_default="0.4")
    recency: Mapped[float] = mapped_column(Numeric(5, 4, asdecimal=False), nullable=False, server_default="0.3")
    importance: Mapped[float] = mapped_column(Numeric(5, 4, asdecimal=False), nullable=False, server_default="0.2")
    user_preference: Mapped[float] = mapped_column(Numeric(5, 4, asdecimal=False), nullable=False, server_default="0.1")
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        # Load-bearing, not defensive: effective_weights() uses one_or_none(),
        # and a duplicate profile raises MultipleResultsFound inside a bare
        # except, i.e. a silent reversion to default weights.
        UniqueConstraint("workspace_id", "user_id", name="uq_ranking_weight_profiles_workspace_user"),
        Index("idx_ranking_weight_profiles_workspace_id", "workspace_id"),
    )


class MemoryRecord(Base):
    __tablename__ = "memory_records"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    content: Mapped[dict] = mapped_column(JSON, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    importance: Mapped[float] = mapped_column(Float, default=0.5)
    freshness_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id"))
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("memory_records.id"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="memory_records")
    source_document: Mapped["Document | None"] = relationship("Document", back_populates="memory_records")

    __table_args__ = (
        Index("idx_memory_records_workspace_type", "workspace_id", "type"),
        Index("idx_memory_records_workspace_freshness", "workspace_id", "freshness_at"),
    )


class ScaleMemoryNode(Base):
    __tablename__ = "scale_memory_nodes"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    tier: Mapped[str] = mapped_column(String(20), nullable=False)  # SUB_DAILY, DAILY, WEEKLY, MONTHLY, ANNUAL, NORTH_STAR
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    key_insights: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    friction_points: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    unresolved_questions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    action_commitments: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    embedding = Column(Vector(1536), nullable=True)
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user: Mapped["User"] = relationship("User", back_populates="scale_memories")
    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="scale_memories")

    __table_args__ = (
        Index("idx_scale_memory_user_tier", "user_id", "tier", "period_start"),
        Index("idx_scale_memory_workspace_tier", "workspace_id", "tier", "period_start"),
    )


class SovereignIdentity(Base):
    __tablename__ = "sovereign_identities"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    did: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    encrypted_private_key: Mapped[str] = mapped_column(EncryptedString, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user: Mapped["User"] = relationship("User", back_populates="sovereign_identity")

    __table_args__ = (
        Index("idx_sovereign_identity_user_id", "user_id"),
        Index("idx_sovereign_identity_did", "did"),
    )


class VerifiableCredential(Base):
    __tablename__ = "verifiable_credentials"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    credential_type: Mapped[str] = mapped_column(String(100), nullable=False)
    subject_did: Mapped[str] = mapped_column(String(255), nullable=False)
    issuer_did: Mapped[str] = mapped_column(String(255), nullable=False)
    claims: Mapped[dict] = mapped_column(JSON, nullable=False)
    proof: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user: Mapped["User"] = relationship("User", back_populates="verifiable_credentials")
    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="verifiable_credentials")

    __table_args__ = (
        Index("idx_vc_user_status", "user_id", "status"),
        Index("idx_vc_workspace_status", "workspace_id", "status"),
        Index("idx_vc_credential_type", "credential_type"),
    )


class CrdtSyncDelta(Base):
    __tablename__ = "crdt_sync_deltas"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    client_id: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    hlc_timestamp: Mapped[str] = mapped_column(String(100), nullable=False)
    operation: Mapped[str] = mapped_column(String(20), nullable=False)
    encrypted_payload: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["User"] = relationship("User", back_populates="crdt_deltas")
    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="crdt_deltas")

    __table_args__ = (
        Index("idx_crdt_workspace_entity", "workspace_id", "entity_type", "hlc_timestamp"),
        Index("idx_crdt_user_hlc", "user_id", "hlc_timestamp"),
    )


class ProactiveProposal(Base):
    __tablename__ = "proactive_proposals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(50), nullable=False)  # UPCOMING_EVENT, APPLICATION_DEADLINE, COMMITMENT_GAP, SYSTEM_OPTIMIZATION
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_action: Mapped[str] = mapped_column(String(100), nullable=False)  # PREPARE_BRIEF, FOLLOW_UP_EMAIL, AUDIT_DOCUMENTS, SCHEDULE_BLOCK
    action_payload: Mapped[dict] = mapped_column(JSON, default=dict)
    urgency: Mapped[str] = mapped_column(String(20), default="MEDIUM")  # LOW, MEDIUM, HIGH, CRITICAL
    status: Mapped[str] = mapped_column(String(20), default="PENDING")  # PENDING, ACCEPTED, DISMISSED, EXPIRED
    relevance_score: Mapped[float] = mapped_column(Float, default=0.8)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dismissed_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user: Mapped["User"] = relationship("User", back_populates="proactive_proposals")
    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="proactive_proposals")

    __table_args__ = (
        Index("idx_proposals_workspace_status", "workspace_id", "status"),
        Index("idx_proposals_user_status", "user_id", "status"),
        Index("idx_proposals_trigger_type", "trigger_type"),
    )


class Entity(Base):
    __tablename__ = "entities"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    type: Mapped[str] = mapped_column(String(100), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(500), nullable=False)
    aliases: Mapped[list[str] | None] = mapped_column(ARRAY(String(255)))
    embedding_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="entities")
    out_relations: Mapped[list["Relationship"]] = relationship("Relationship", foreign_keys="Relationship.from_entity_id", back_populates="from_entity", cascade="all, delete-orphan")
    in_relations: Mapped[list["Relationship"]] = relationship("Relationship", foreign_keys="Relationship.to_entity_id", back_populates="to_entity", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_entities_workspace_id", "workspace_id"),
        Index("idx_entities_workspace_type", "workspace_id", "type"),
    )


class Relationship(Base):
    __tablename__ = "relationships"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    from_entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    to_entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    relation_type: Mapped[str] = mapped_column(String(100), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source_memory_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    from_entity: Mapped["Entity"] = relationship("Entity", foreign_keys=[from_entity_id], back_populates="out_relations")
    to_entity: Mapped["Entity"] = relationship("Entity", foreign_keys=[to_entity_id], back_populates="in_relations")

    __table_args__ = (
        Index("idx_relationships_from_entity", "from_entity_id"),
        Index("idx_relationships_to_entity", "to_entity_id"),
    )


class Embedding(Base):
    __tablename__ = "embeddings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_type: Mapped[str] = mapped_column(String(50), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    vector = Column(Vector(1536))
    model_version: Mapped[str] = mapped_column(String(100), default="gemini-embedding-2")
    dimensions: Mapped[int | None] = mapped_column(Integer)
    source_table: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("idx_embeddings_workspace_id", "workspace_id"),
        Index("idx_embeddings_source", "source_type", "source_id"),
    )


class Resume(Base):
    __tablename__ = "resumes"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    variant_type: Mapped[str] = mapped_column(String(50), nullable=False)
    content: Mapped[dict] = mapped_column(JSON, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    generated_from_snapshot: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="resumes")
    sources: Mapped[list["ResumeSource"]] = relationship("ResumeSource", back_populates="resume", cascade="all, delete-orphan")

    __table_args__ = (Index("idx_resumes_workspace_id", "workspace_id"),)


class ResumeArtifact(Base):
    """Compiled document output (PDF/DOCX/HTML) for a resume variant.

    Bytes are stored inline (resume documents are small, <2MB) so downloads
    work without object storage; storage_key is reserved for S3 offload.
    """
    __tablename__ = "resume_artifacts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    resume_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False)
    artifact_kind: Mapped[str] = mapped_column(String(30), default="resume")  # resume | cover_letter | cheatsheet
    template_slug: Mapped[str | None] = mapped_column(String(50))
    format: Mapped[str] = mapped_column(String(10), nullable=False)  # pdf | docx | html
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    media_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("idx_resume_artifacts_resume_id", "resume_id"),
        Index("idx_resume_artifacts_workspace_id", "workspace_id"),
    )


class ResumeSource(Base):
    """Overleaf-style source file for a resume (Typst/LaTeX/HTML).

    Stores the raw markup that powers the split-pane Monaco editor.
    Canonical JSON `Resume.content` stays the structured source of truth;
    this table holds the transpiled Typst/LaTeX text for live WASM compile.
    One resume can have multiple source files (main.typ + includes) but MVP
    uses a single `main.typ` / `main.tex` file.
    """

    __tablename__ = "resume_sources"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    resume_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    path: Mapped[str] = mapped_column(String(500), default="main.typ")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    lang: Mapped[str] = mapped_column(String(20), default="typst")  # typst | latex | html
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    resume: Mapped["Resume"] = relationship("Resume", back_populates="sources")
    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="resume_sources")

    __table_args__ = (
        Index("idx_resume_sources_resume_id", "resume_id"),
        Index("idx_resume_sources_workspace_id", "workspace_id"),
        Index("idx_resume_sources_resume_path", "resume_id", "path"),
    )


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    job_external_id: Mapped[str | None] = mapped_column(String(500))
    platform: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="DRAFT")
    resume_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    cover_letter: Mapped[str | None] = mapped_column(Text)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str | None] = mapped_column(String(50))
    outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str | None] = mapped_column(String(255))
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="applications")

    __table_args__ = (
        Index("idx_applications_workspace_id", "workspace_id"),
        Index("idx_applications_workspace_status", "workspace_id", "status"),
    )


class ScheduleEvent(Base):
    __tablename__ = "schedule_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    conflict_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="schedule_events")

    __table_args__ = (
        Index("idx_schedule_events_workspace_id", "workspace_id"),
        Index("idx_schedule_events_workspace_date", "workspace_id", "date"),
    )


class Agent(Base):
    __tablename__ = "agents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="IDLE")
    version: Mapped[str] = mapped_column(String(50), default="0.1.0")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    capabilities: Mapped[list[str]] = mapped_column(ARRAY(String(255)), default=list)
    permissions: Mapped[dict] = mapped_column(JSON, default=dict)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id"))
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user: Mapped["User | None"] = relationship("User", back_populates="agents")
    workspace: Mapped["Workspace | None"] = relationship("Workspace", back_populates="agents")
    executions: Mapped[list["AgentExecution"]] = relationship("AgentExecution", back_populates="agent", cascade="all, delete-orphan")

    __table_args__ = (Index("idx_agents_workspace_id", "workspace_id"),)


class AgentExecution(Base):
    __tablename__ = "agent_executions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    input: Mapped[dict] = mapped_column(JSON, default=dict)
    output: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    tokens_used: Mapped[int | None] = mapped_column(Integer)
    cost: Mapped[float | None] = mapped_column(Float)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    response_time_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    agent: Mapped["Agent"] = relationship("Agent", back_populates="executions")

    __table_args__ = (Index("idx_agent_executions_agent_id", "agent_id"),)


class AgentAction(Base):
    __tablename__ = "agent_actions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    agent_name: Mapped[str] = mapped_column(String(100), nullable=False)
    action_type: Mapped[str] = mapped_column(String(100), nullable=False)
    input_ref: Mapped[str | None] = mapped_column(String(1000))
    output_ref: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(20), default="STARTED")
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    tokens_used: Mapped[int | None] = mapped_column(Integer)
    cost: Mapped[float | None] = mapped_column(Float)
    idempotency_key: Mapped[str | None] = mapped_column(String(255))
    approval_request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="agent_actions")

    __table_args__ = (
        Index("idx_agent_actions_workspace_created", "workspace_id", "created_at"),
        Index("idx_agent_actions_workspace_agent", "workspace_id", "agent_name"),
    )


class Conversation(Base):
    """A server-side chat transcript.

    The transcript used to live only in the browser origin's localStorage, which
    made it single-device, destructible by a site-data clear, and stored resume
    PII in plaintext outside any access control. Moving it here puts it behind the
    same workspace authorization and RLS posture as every other tenant row.
    """

    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    title: Mapped[str | None] = mapped_column(String(200))
    agent_name: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="conversations")
    messages: Mapped[list["ChatMessage"]] = relationship("ChatMessage", back_populates="conversation", cascade="all, delete-orphan", order_by="ChatMessage.seq")

    __table_args__ = (Index("idx_conversations_workspace_updated", "workspace_id", "updated_at"),)


class ChatMessage(Base):
    """One persisted turn of a conversation.

    `client_id` is frontend-generated and unique per conversation: the client
    retries writes, so the unique constraint plus an upsert is what stops a retry
    from producing a second row. `reply_to` holds the paired user message's
    client_id (not its UUID) so the pairing survives cross-device replay.

    No relationship to Workspace, matching ResumeArtifact: the column is there for
    RLS, and adding a second ORM path to the same parent invites write conflicts.
    """

    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # Per-conversation insertion counter. `created_at` alone cannot order turns:
    # now() has microsecond resolution but two turns written inside the same
    # millisecond tie, and a tie means a transcript that renders out of order.
    seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # user | agent
    text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="complete")
    agent_name: Mapped[str | None] = mapped_column(String(100))
    confidence: Mapped[float | None] = mapped_column(Float)
    tool_calls: Mapped[list | None] = mapped_column(JSON, default=list)
    citations: Mapped[list | None] = mapped_column(JSON, default=list)
    proposals: Mapped[list | None] = mapped_column(JSON, default=list)
    questions: Mapped[list | None] = mapped_column(JSON, default=list)
    action_chips: Mapped[list | None] = mapped_column(JSON, default=list)
    attachments: Mapped[list | None] = mapped_column(JSON, default=list)
    plan: Mapped[dict | None] = mapped_column(JSON)
    phases: Mapped[list | None] = mapped_column(JSON, default=list)
    error_: Mapped[dict | None] = mapped_column("error", JSON)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    highway: Mapped[str | None] = mapped_column(String(50))
    s1_latency_ms: Mapped[int | None] = mapped_column(Integer)
    s2_latency_ms: Mapped[int | None] = mapped_column(Integer)
    workflow_id: Mapped[str | None] = mapped_column(String(100))
    reply_to: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="messages")

    __table_args__ = (
        Index("idx_chat_messages_conversation_created", "conversation_id", "created_at"),
        Index("idx_chat_messages_workspace_id", "workspace_id"),
        UniqueConstraint("conversation_id", "client_id", name="uq_chat_messages_conversation_client"),
    )
    # seq is an implementation detail for ordering, not part of the wire contract,
    # so it is absent from MessageResponse.


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # IDEM-SCOPE-01 (0038): identity is (tenant, workspace, actor, key, path).
    # '' sentinel for absent scope (NULLs are distinct in UNIQUE constraints
    # and would silently permit cross-boundary collisions).
    tenant_id: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    workspace_id: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    actor: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    request_path: Mapped[str] = mapped_column(String(255), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "workspace_id", "actor", "idempotency_key", "request_path",
            name="uq_idempotency_scoped",
        ),
        Index("idx_idempotency_expires", "expires_at"),
        Index("idx_idempotency_scope_expires", "tenant_id", "workspace_id", "expires_at"),
    )


class AgentApproval(Base):
    __tablename__ = "agent_approvals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"))
    agent_name: Mapped[str] = mapped_column(String(100), nullable=False)
    action_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    requested_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("idx_agent_approvals_workspace_status", "workspace_id", "status"),
        Index("idx_agent_approvals_workspace_created", "workspace_id", "created_at"),
    )


class LoopCheckpoint(Base):
    __tablename__ = "loop_checkpoints"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_id: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    workspace_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # LOOP-RESUME-01 (0039): tenant binding for resume isolation parity.
    tenant_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    state_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    state_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("idx_loop_checkpoints_workspace_id", "workspace_id"),
        Index("idx_loop_checkpoints_request_id", "request_id"),
    )


class ToolIdempotency(Base):
    """Durable side-effect idempotency for consequential tool calls (Phase B).

    One row per (workspace_id, idem_key). IDEM-RACE-01 atomic-claim protocol:
    - a claimant INSERTs status='claimed' + claim_token + lease; on UNIQUE
      conflict it observes instead of executing (loser never executes);
    - the winner executes, then UPDATEs to 'succeeded' (+result) or 'failed';
    - stale leases (worker death) are stealable after expiry; 'failed' rows
      are reclaimable. The in-memory LRU remains a succeeded-only fast path.
    """

    __tablename__ = "tool_idempotency"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    idem_key: Mapped[str] = mapped_column(String(255), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(255), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    request_id: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="success")
    result_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    # IDEM-RACE-01 (0039): claim ownership + lease for crash recovery.
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("workspace_id", "idem_key", name="uq_tool_idempotency_ws_key"),
        Index("idx_tool_idempotency_ws_tool", "workspace_id", "tool_name"),
        Index("idx_tool_idem_claim", "workspace_id", "idem_key"),
    )


class LearningEvent(Base):
    """Durable learning admission ledger + idempotency anchor (Muse learning completion).

    One row per (workspace_id, event_id). The UNIQUE constraint is the
    correctness mechanism: concurrent duplicate learning submissions race on
    INSERT and exactly one wins; losers return idempotent/duplicate instead of
    persisting a second copy. Learned state itself lives in `entities`
    (preference/skill/...); this table is the auditable admission record that
    survives process restarts.
    """

    __tablename__ = "learning_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    signal_type: Mapped[str] = mapped_column(String(50), nullable=False, default="trajectory")
    source: Mapped[str] = mapped_column(String(50), nullable=False, default="trajectory_feedback")
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="admitted")
    reason: Mapped[str] = mapped_column(String(200), nullable=False, default="admitted")
    correlation_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("workspace_id", "event_id", name="uq_learning_events_ws_event"),
        Index("idx_learning_events_workspace", "workspace_id"),
        Index("idx_learning_events_ws_status", "workspace_id", "status"),
        Index("idx_learning_events_event_id", "event_id"),
    )


class ApprovalRequest(Base):
    __tablename__ = "approval_request"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    action_type: Mapped[str] = mapped_column(String(50), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scope_claims: Mapped[dict | None] = mapped_column(JSON)
    ttl_seconds: Mapped[int] = mapped_column(Integer, default=300)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("workspace_id", "idempotency_key", name="uq_approval_workspace_idempotency"),
        Index("idx_approval_workspace_status_expiry", "workspace_id", "status", "expires_at"),
    )


class ApprovalDecision(Base):
    __tablename__ = "approval_decision"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    approval_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("approval_request.id", ondelete="CASCADE"), nullable=False)
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    decided_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    client_context: Mapped[dict | None] = mapped_column(JSON)


class Permission(Base):
    __tablename__ = "permissions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    connector_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    agent_name: Mapped[str] = mapped_column(String(100), nullable=False)
    action_type: Mapped[str] = mapped_column(String(100), nullable=False)
    scope: Mapped[str] = mapped_column(String(50), nullable=False)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="permissions")

    __table_args__ = (
        Index("idx_permissions_workspace_id", "workspace_id"),
        Index("idx_permissions_workspace_agent", "workspace_id", "agent_name"),
    )


class Event(Base):
    __tablename__ = "events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    type: Mapped[str] = mapped_column(String(100), nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="PUBLISHED")
    priority: Mapped[str] = mapped_column(String(20), default="NORMAL")
    correlation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    causation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"))
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=3)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("idx_events_tenant_type", "tenant_id", "type"),
        Index("idx_events_tenant_status", "tenant_id", "status"),
        Index("idx_events_correlation_id", "correlation_id"),
        Index("idx_events_workspace_id", "workspace_id"),
    )


class EventSubscription(Base):
    __tablename__ = "event_subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    handler_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    handler_type: Mapped[str] = mapped_column(String(50), default="service")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    filters: Mapped[dict | None] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DeadLetterEvent(Base):
    __tablename__ = "dead_letter_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    original_event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    error: Mapped[str] = mapped_column(Text, nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, default=1)
    last_error_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OutboxEvent(Base):
    """Transactional outbox ledger — fixes the DB+Redis dual-write hazard.

    Writers MUST insert via ``services.outbox.record_outbox_event`` inside the
    same DB transaction as the domain write, then commit once. A relay
    (``publish_due_events``) later claims due rows and publishes them to the
    broker. If the transaction rolls back, the outbox row vanishes with it —
    no ghost jobs in Redis. If the relay crashes after publish but before
    marking, at-least-once delivery applies: consumers must be idempotent.

    Statuses: pending → claimed → published | (pending retry) → failed.
    Loop 2 wires real broker publish + existing publishers; this slice is the
    table + writer + atomic claim + stub relay (ADR-045).
    """

    __tablename__ = "outbox_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("idx_outbox_status_due", "status", "next_attempt_at"),
        Index("idx_outbox_workspace_id", "workspace_id"),
        Index("idx_outbox_created_at", "created_at"),
    )


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), unique=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    plan: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active")
    current_period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    current_period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(255))
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Webhook(Base):
    __tablename__ = "webhooks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    secret: Mapped[str] = mapped_column(String(512), nullable=False)
    events: Mapped[list] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=3)
    timeout_ms: Mapped[int] = mapped_column(Integer, default=5000)
    connector_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("connectors.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    connector: Mapped["Connector | None"] = relationship("Connector", back_populates="webhooks")


class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    webhook_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("webhooks.id", ondelete="CASCADE"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(255), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    status_code: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[str | None] = mapped_column(Text)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UsageRecord(Base):
    __tablename__ = "usage_records"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    metric: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("idx_usage_records_tenant_metric", "tenant_id", "metric", "timestamp"),)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    channel: Mapped[str | None] = mapped_column(String(20), nullable=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    recipient: Mapped[str | None] = mapped_column(String(500), nullable=True)
    subject: Mapped[str | None] = mapped_column(String(500), nullable=True)
    priority: Mapped[str] = mapped_column(String(20), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    workspace: Mapped["Workspace"] = relationship("Workspace", back_populates="notifications")

    __table_args__ = (
        Index("idx_notifications_workspace_id", "workspace_id"),
        Index("idx_notifications_workspace_read", "workspace_id", "read"),
        Index("idx_notifications_workspace_type", "workspace_id", "type"),
    )


class Integration(Base):
    __tablename__ = "integrations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="disconnected")
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("user_id", "provider"),)


class Plugin(Base):
    __tablename__ = "plugins"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[str] = mapped_column(String(50), nullable=False)
    author: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    license: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(20), default="REGISTERED")
    permissions: Mapped[dict] = mapped_column(JSON, default=dict)
    capabilities: Mapped[list[str]] = mapped_column(ARRAY(String(255)), default=list)
    hooks: Mapped[list[str]] = mapped_column(ARRAY(String(255)), default=list)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(255)), default=list)
    entry_point: Mapped[str] = mapped_column(String(500), nullable=False)
    tenant_id: Mapped[str | None] = mapped_column(String(255))
    homepage: Mapped[str | None] = mapped_column(String(1000))
    repository: Mapped[str | None] = mapped_column(String(1000))
    icon: Mapped[str | None] = mapped_column(String(1000))
    config_schema: Mapped[dict | None] = mapped_column(JSON)
    code: Mapped[str | None] = mapped_column(Text)
    min_app_version: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (Index("idx_plugins_tenant_status", "tenant_id", "status"),)


class PluginExecution(Base):
    __tablename__ = "plugin_executions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plugin_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("plugins.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    output: Mapped[dict | None] = mapped_column(JSON)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("idx_plugin_executions_plugin_id", "plugin_id"),)


class AgentSchedule(Base):
    __tablename__ = "agent_schedules"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    cron: Mapped[str] = mapped_column(String(100), nullable=False)
    input: Mapped[dict] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Last successful trigger (set by daemon inline execution or worker after queue run)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (Index("idx_agent_schedules_agent_id", "agent_id"),)


Workspace.notifications = relationship("Notification", back_populates="workspace", cascade="all, delete-orphan")


class GmailWatch(Base):
    __tablename__ = "gmail_watches"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[str] = mapped_column(String(36), nullable=False)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    topic: Mapped[str] = mapped_column(String(512), nullable=False)
    channel_id: Mapped[str] = mapped_column(String(255), nullable=False)
    channel_token: Mapped[str | None] = mapped_column(String(255))
    resource_id: Mapped[str | None] = mapped_column(String(255))
    history_id: Mapped[str | None] = mapped_column(String(64))
    expiration: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    last_reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("workspace_id"),
        Index("idx_gmail_watches_channel_id", "channel_id"),
        Index("idx_gmail_watches_status_expiration", "status", "expiration"),
    )


class ProviderKey(Base):
    """Bring-Your-Own-Key: encrypted per-user / per-workspace LLM provider credentials.

    Resolution priority:
      1. workspace-scoped key (user_id + workspace_id + provider)
      2. user-global key (user_id + workspace_id IS NULL + provider)
      3. system env fallback (settings.llm_api_key)
    """

    __tablename__ = "provider_keys"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)  # openai | anthropic | google | mistral | etc.
    encrypted_key: Mapped[str] = mapped_column(Text, nullable=False)
    key_hint: Mapped[str] = mapped_column(String(20), nullable=False)  # e.g. sk-...abcd  (last 4)
    key_prefix: Mapped[str] = mapped_column(String(12), nullable=False)  # e.g. sk-proj
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_valid: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validation_error: Mapped[str | None] = mapped_column(String(1000))
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    custom_models: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("user_id", "workspace_id", "provider", name="uq_provider_keys_user_ws_provider"),
        Index("idx_provider_keys_user_provider", "user_id", "provider"),
        Index("idx_provider_keys_workspace_provider", "workspace_id", "provider"),
        Index("idx_provider_keys_user_ws", "user_id", "workspace_id"),
    )


class MemoryVersion(Base):
    """Durable version history for Memory rows — fixes EXC-P12-03 (in-memory only).

    Each update to a Memory snapshots the diff (changes) + full new snapshot.
    Supersession via Memory.supersedes_id handles logical chain; this table
    handles field-level audit/history across restarts.
    """

    __tablename__ = "memory_versions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    memory_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("memories.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    changes: Mapped[dict] = mapped_column(JSON, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("memory_id", "version_number", name="uq_memory_version_number"),
        Index("idx_memory_versions_memory_id", "memory_id"),
        Index("idx_memory_versions_workspace_id", "workspace_id"),
        Index("idx_memory_versions_created_at", "created_at"),
    )


class DocumentChunk(Base):
    """Persisted chunk provenance — fixes EXC-P12-04 (chunk->embedding not wired).

    Ingestion pipeline's chunk_text() output is persisted here with offsets,
    token_count, and linkage to embeddings table (source_type=document_chunk).
    Enables hybrid vector+keyword+graph retrieval over actual chunk vectors.
    """

    __tablename__ = "document_chunks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    document_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(EncryptedString, nullable=False)
    start_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    end_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("embeddings.id", ondelete="SET NULL"), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("document_version_id", "chunk_index", name="uq_chunk_version_index"),
        Index("idx_document_chunks_workspace", "workspace_id"),
        Index("idx_document_chunks_document", "document_id"),
        Index("idx_document_chunks_version", "document_version_id"),
        Index("idx_document_chunks_embedding", "embedding_id"),
    )


class RetentionRun(Base):
    """Retention purge audit row — DPIA 4.6 evidence.

    Each retention policy execution logs tenant, policy JSON, started/finished,
    status, and records_affected. Enables DPIA to show purge logs, not just design.
    """

    __tablename__ = "retention_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    policy: Mapped[dict] = mapped_column(JSON, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")
    records_affected: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("idx_retention_runs_tenant", "tenant_id"),
        Index("idx_retention_runs_created", "created_at"),
    )


class Organization(Base):
    """Hierarchical organizational units (organizations, departments, teams)."""

    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    type: Mapped[str] = mapped_column(String(50), default="organization")  # organization | department | team
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    allowed_domains: Mapped[list | None] = mapped_column(JSON, default=list, nullable=True)
    default_role: Mapped[str] = mapped_column(String(50), default="member")
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    children: Mapped[list["Organization"]] = relationship("Organization", back_populates="parent", cascade="all, delete-orphan")
    parent: Mapped["Organization | None"] = relationship("Organization", back_populates="children", remote_side=[id])
    members: Mapped[list["OrganizationMember"]] = relationship("OrganizationMember", back_populates="organization", cascade="all, delete-orphan")
    invitations: Mapped[list["OrganizationInvitation"]] = relationship("OrganizationInvitation", back_populates="organization", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_organizations_tenant", "tenant_id"),
        Index("idx_organizations_workspace", "workspace_id"),
        Index("idx_organizations_parent", "parent_id"),
    )


class OrganizationMember(Base):
    """Membership of users in organizational units with specific roles."""

    __tablename__ = "organization_members"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(50), default="member")  # admin | lead | member | viewer
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | invited | suspended
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    organization: Mapped["Organization"] = relationship("Organization", back_populates="members")
    user: Mapped["User"] = relationship("User")

    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_org_member"),
        Index("idx_org_members_org", "organization_id"),
        Index("idx_org_members_user", "user_id"),
    )


class OrganizationInvitation(Base):
    """Pending email invitations with token verification and expiry."""

    __tablename__ = "organization_invitations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(50), default="member")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | accepted | revoked
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    organization: Mapped["Organization"] = relationship("Organization", back_populates="invitations")

    __table_args__ = (
        Index("idx_org_invitations_org", "organization_id"),
        Index("idx_org_invitations_tenant", "tenant_id"),
        Index("idx_org_invitations_email", "email"),
        Index("idx_org_invitations_token", "token_hash"),
    )


class MarketplaceListing(Base):
    """Curated enterprise marketplace listings for plugins and extensions."""

    __tablename__ = "marketplace_listings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plugin_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("plugins.id", ondelete="SET NULL"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)  # Integration | Analytics | AI | Productivity | Data | Security
    author: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[str] = mapped_column(String(50), nullable=False, default="1.0.0")
    icon_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=True)
    rating: Mapped[float] = mapped_column(Float, default=5.0)
    install_count: Mapped[int] = mapped_column(Integer, default=0)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    config_schema: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    reviews: Mapped[list["MarketplaceReview"]] = relationship("MarketplaceReview", back_populates="listing", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_marketplace_listings_category", "category"),
        Index("idx_marketplace_listings_slug", "slug"),
    )


class MarketplaceReview(Base):
    """User ratings and reviews for marketplace plugins."""

    __tablename__ = "marketplace_reviews"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    listing_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("marketplace_listings.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)  # 1 to 5
    review: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    listing: Mapped["MarketplaceListing"] = relationship("MarketplaceListing", back_populates="reviews")
    user: Mapped["User"] = relationship("User")

    __table_args__ = (
        UniqueConstraint("listing_id", "user_id", name="uq_listing_user_review"),
        Index("idx_marketplace_reviews_listing", "listing_id"),
        Index("idx_marketplace_reviews_user", "user_id"),
    )


class WorkspacePluginInstall(Base):
    """Server-persisted plugin installation state per workspace."""

    __tablename__ = "workspace_plugin_installs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    listing_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("marketplace_listings.id", ondelete="CASCADE"), nullable=False)
    installed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    installed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    listing: Mapped["MarketplaceListing"] = relationship("MarketplaceListing")

    __table_args__ = (
        UniqueConstraint("workspace_id", "listing_id", name="uq_ws_plugin_install"),
        Index("idx_ws_plugin_installs_ws", "workspace_id"),
        Index("idx_ws_plugin_installs_listing", "listing_id"),
    )


class AuditEvent(Base):
    """Immutable audit event log for compliance, tracking actor actions on resources."""

    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    actor_id: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(120), nullable=False)
    resource: Mapped[str] = mapped_column(String(80), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tenant_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    metadata_json: Mapped[dict | None] = mapped_column("metadata", JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        Index("idx_audit_events_tenant_action", "tenant_id", "action"),
        Index("idx_audit_events_created_at", "created_at"),
    )


class VaultSyncConflictHistory(Base):
    """Durable record of conflict resolutions recorded for a vault connector.

    The active conflict ledger lives in ``connectors.config["conflicts"]`` and is
    replaced wholesale on every client report, so it cannot answer "what did I do
    with this conflict?" once the entry is gone. This table can: one insert-once
    row per ``(connector_id, conflict_id)``, first recorded resolution wins, and a
    repeated resolve echoes the recorded row instead of mutating it.
    """

    __tablename__ = "vault_sync_conflict_history"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    connector_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("connectors.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    conflict_id: Mapped[str] = mapped_column(String(200), nullable=False)
    file: Mapped[str] = mapped_column(String(1000), nullable=False)
    conflict_file: Mapped[str] = mapped_column(String(1000), nullable=False)
    local_head: Mapped[str | None] = mapped_column(String(100), nullable=True)
    remote_head: Mapped[str | None] = mapped_column(String(100), nullable=True)
    detected_at: Mapped[str | None] = mapped_column(String(100), nullable=True)
    resolved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolution: Mapped[str] = mapped_column(String(20), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "connector_id",
            "conflict_id",
            name="uq_vault_sync_conflict_history_connector_conflict",
        ),
        Index(
            "idx_vault_sync_conflict_history_connector_detected",
            "connector_id",
            "detected_at",
        ),
    )
