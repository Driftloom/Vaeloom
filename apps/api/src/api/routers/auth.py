import asyncio
import contextlib
import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_db
from ..dependencies import get_current_user
from ..errors import ApiError
from ..middleware.rate_limit import rate_limit
from ..models.schema import AuthSession, OnboardingState, Tenant
from ..schemas.auth import (
    AuthResponse,
    ForgotPasswordRequest,
    LoginRequest,
    MeCapabilities,
    MeResponse,
    MfaSetupResponse,
    MfaVerifyRequest,
    RefreshRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    SessionListResponse,
    SignupRequest,
    VerifyEmailRequest,
)
from ..services.auth_service import auth_service
from ..services.saml_request_cache import saml_request_cache, validate_relay_state
from ..services.session_cookies import (
    clear_auth_cookies,
    read_refresh_cookie,
    set_auth_cookies,
    wants_cookie_only,
)
from ..services.sso import SSOConfig, get_sso_provider
from ..services.workspace_service import workspace_service

logger = logging.getLogger(__name__)

router = APIRouter()

import time as _time
from urllib.parse import urlparse as _urlparse
from xml.sax.saxutils import escape as _xml_escape
from xml.sax.saxutils import quoteattr as _xml_quoteattr

_SSO_STATE_TTL_SECONDS = 900.0
_SSO_STATE_MAX_ENTRIES = 1024
_sso_states: dict[str, tuple[str, str, float]] = {}


def _prune_sso_states() -> None:
    now = _time.monotonic()
    expired = [k for k, v in _sso_states.items() if len(v) < 3 or now >= v[2]]
    for k in expired:
        _sso_states.pop(k, None)
    while len(_sso_states) >= _SSO_STATE_MAX_ENTRIES:
        _sso_states.pop(next(iter(_sso_states)), None)


def _is_email_verified_claim(payload: dict) -> bool:
    user_meta = payload.get("user_metadata") or {}
    app_meta = payload.get("app_metadata") or {}
    return (
        payload.get("email_verified") is True
        or user_meta.get("email_verified") is True
        or app_meta.get("email_verified") is True
        or bool(payload.get("email_confirmed_at"))
        or bool(user_meta.get("email_confirmed_at"))
    )


def _validate_sso_redirect_uri(redirect_uri: str, request: Request | None, provider_config: dict) -> None:
    parsed = _urlparse(redirect_uri)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="Invalid redirect_uri")
    origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/").lower()
    allowed = {str(o).rstrip("/").lower() for o in (settings.allowed_origins or [])}
    explicit = provider_config.get("allowed_redirect_uris") or []
    if redirect_uri in explicit:
        return
    if request is not None:
        allowed.add(str(request.base_url).rstrip("/").lower())
    if origin not in allowed:
        raise HTTPException(status_code=400, detail="redirect_uri origin is not allowed")


def _deliver_credentials(
    auth_response: AuthResponse, request: Request, response: Response
) -> AuthResponse:
    """Hand credentials to a browser client as HttpOnly cookies (GAP-AUTH-01).

    A client that sends ``X-Auth-Mode: cookie`` gets the tokens in ``Set-Cookie``
    only, and the response body fields are blanked so the web bundle never holds a
    credential it could be tricked into leaking. Every other client (TypeScript
    SDK, CLI, Playwright) is untouched and still reads the body, so one endpoint
    serves both without a flag day.

    An MFA challenge carries no credential yet, so it is passed through
    unchanged and the real tokens are set once the code is verified.
    """
    if not wants_cookie_only(request):
        return auth_response
    if not auth_response.access_token:
        return auth_response
    set_auth_cookies(
        response,
        auth_response.access_token,
        auth_response.refresh_token,
        access_ttl=settings.jwt_token_ttl,
        refresh_ttl=settings.jwt_refresh_token_ttl,
    )
    return auth_response.model_copy(update={"access_token": "", "refresh_token": ""})


@router.post("/signup", response_model=AuthResponse, status_code=201)
@rate_limit(max_requests=5, window_seconds=3600)
async def signup(
    dto: SignupRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)
):
    ip_address = request.client.host if request.client else None
    result = await auth_service.signup(
        email=dto.email,
        password=dto.password,
        display_name=dto.display_name,
        ip_address=ip_address,
        invite_token=dto.invitation_token,
        db=db,
    )
    return _deliver_credentials(result, request, response)


@router.post("/login", response_model=AuthResponse)
@rate_limit(max_requests=10, window_seconds=60)
async def login(
    dto: LoginRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)
):
    user_agent = request.headers.get("user-agent")
    ip_address = request.client.host if request.client else None
    result = await auth_service.login(
        email=dto.email,
        password=dto.password,
        user_agent=user_agent,
        ip_address=ip_address,
        db=db,
    )
    return _deliver_credentials(result, request, response)


@router.post("/refresh", response_model=AuthResponse)
@rate_limit(max_requests=20, window_seconds=60)
async def refresh(
    dto: RefreshRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)
):
    user_agent = request.headers.get("user-agent")
    ip_address = request.client.host if request.client else None
    # Cookie first, body second. The browser client cannot read its own cookie,
    # so it sends no body token; the SDK sends no cookie, so it sends the body.
    # Falling back rather than replacing keeps both callers working during the
    # rollout instead of requiring a synchronized deploy.
    token = read_refresh_cookie(request) or dto.refresh_token
    if not token:
        # `refresh_token` is optional so the cookie-only browser client can send
        # an empty body, which means "neither credential" is now reachable and
        # has to fail explicitly. 401 rather than 422, so a client can treat it
        # the same as an expired session.
        raise HTTPException(status_code=401, detail="No refresh credential provided")
    result = await auth_service.refresh_token(
        refresh_token=token,
        user_agent=user_agent,
        ip_address=ip_address,
        db=db,
    )
    return _deliver_credentials(result, request, response)


@router.post("/verify-email")
@rate_limit(max_requests=10, window_seconds=3600)
async def verify_email(dto: VerifyEmailRequest, db: AsyncSession = Depends(get_db)):
    await auth_service.verify_email(token=dto.token, db=db)
    return {"status": "success", "message": "Email verified successfully."}


@router.post("/resend-verification")
@rate_limit(max_requests=5, window_seconds=900)
async def resend_verification(dto: ResendVerificationRequest, db: AsyncSession = Depends(get_db)):
    await auth_service.resend_verification(email=dto.email, db=db)
    return {
        "status": "success",
        "message": "If an account with that email exists and is unverified, a new verification link has been sent.",
    }


@router.get("/sessions", response_model=SessionListResponse)
async def list_sessions(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    user_id = current_user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    sessions = await auth_service.list_user_sessions(
        user_id=user_id,
        current_jti=current_user.get("jti"),
        db=db,
    )
    return SessionListResponse(sessions=sessions)


@router.delete("/sessions/{session_id}", status_code=204)
async def revoke_session(
    session_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    user_id = current_user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    success = await auth_service.revoke_user_session(
        user_id=user_id,
        session_id=session_id,
        db=db,
    )
    if not success:
        raise HTTPException(status_code=404, detail="Session not found")
    return None


@router.post("/sessions/revoke-others")
async def revoke_other_sessions(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    user_id = current_user.get("sub")
    current_jti = current_user.get("jti")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    count = await auth_service.revoke_other_sessions(
        user_id=user_id,
        current_jti=current_jti,
        db=db,
    )
    return {"status": "success", "revoked_count": count}


@router.post("/forgot-password")
@rate_limit(max_requests=5, window_seconds=900)
async def forgot_password(dto: ForgotPasswordRequest, db: AsyncSession = Depends(get_db)):
    await auth_service.request_password_reset(email=dto.email, db=db)
    return {
        "status": "success",
        "message": "If an account with that email exists, password reset instructions have been sent.",
    }


@router.post("/reset-password")
@rate_limit(max_requests=5, window_seconds=900)
async def reset_password(dto: ResetPasswordRequest, db: AsyncSession = Depends(get_db)):
    if not dto.token and dto.email:
        await auth_service.request_password_reset(email=dto.email, db=db)
        return {
            "status": "success",
            "message": "If an account with that email exists, password reset instructions have been sent.",
        }

    if not dto.token:
        raise HTTPException(status_code=400, detail="Reset token is required")

    new_password = dto.password or dto.new_password
    if not new_password:
        raise HTTPException(status_code=400, detail="New password is required")

    await auth_service.reset_password_with_token(token=dto.token, new_password=new_password, db=db)
    return {
        "status": "success",
        "message": "Password has been successfully reset.",
    }


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Revoke the caller's own session.

    Scoped to this token's `jti`. The previous implementation revoked every
    ACTIVE session for the user, so signing out on one device silently signed
    the user out of all of them. Bulk revocation belongs to
    `POST /auth/sessions/revoke-others`.

    The cookies are cleared unconditionally, including when the session was
    already expired. Otherwise a stale cookie would survive a "successful"
    logout and the user would appear signed in until it aged out.
    """
    clear_auth_cookies(response)
    jti = current_user.get("jti")
    if jti:
        auth_service.revoke_token(jti=jti)
        await db.execute(
            update(AuthSession)
            .where(AuthSession.jti == jti, AuthSession.status == "ACTIVE")
            .values(status="REVOKED")
        )
        await db.commit()
    return None


@router.get("/me", response_model=MeResponse)
async def me(current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    user_id = current_user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")

    user = await auth_service.validate_user(user_id=user_id, db=db)
    if not user:
        email = current_user.get("email")
        if email:
            import uuid as _uuid

            from sqlalchemy import func, text

            from ..models.schema import User as _User

            with contextlib.suppress(Exception):
                await db.execute(
                    text("SELECT set_config('app.lookup_email', :email, true)"),
                    {"email": str(email).strip().lower()},
                )

            if not _is_email_verified_claim(current_user):
                raise HTTPException(status_code=401, detail="Email must be verified before linking account")
            res = await db.execute(select(_User).where(func.lower(_User.email) == str(email).strip().lower()))
            existing_user = res.scalar_one_or_none()
            if existing_user:
                user = existing_user
            else:
                from ..services.tenant_provisioning import tenant_provisioner

                try:
                    parsed_uid = _uuid.UUID(str(user_id))
                except (ValueError, TypeError):
                    raise HTTPException(status_code=401, detail="Invalid user identifier")

                clean_email = str(email).strip().lower()
                metadata = current_user.get("user_metadata", {}) or {}
                display_name = metadata.get("full_name") or metadata.get("name") or current_user.get("name") or clean_email.split("@")[0]

                # Provision an isolated personal tenant (A1) with app.lookup_slug
                # set first so INSERT ... RETURNING passes p_tenants_select RLS
                # on PostgreSQL FORCE RLS (fixes VAELOOM-API-3).
                tenant = await tenant_provisioner._create_personal_tenant(
                    db, clean_email, display_name
                )
                await tenant_provisioner._set_guc(db, "app.tenant_id", str(tenant.id))
                await tenant_provisioner._set_guc(db, "app.user_id", str(parsed_uid))

                user_obj = _User(
                    id=parsed_uid,
                    email=clean_email,
                    display_name=display_name,
                    tenant_id=tenant.id,
                    auth_provider="supabase",
                    status="ACTIVE",
                )
                db.add(user_obj)
                await db.flush()
                await db.refresh(user_obj)
                user = user_obj
        else:
            raise HTTPException(status_code=401, detail="User not found or inactive")

    # Establish RLS session context for workspace query and possible default workspace creation
    try:
        from ..middleware.tenant import set_rls_session_vars
        await set_rls_session_vars(
            db,
            tenant_id=str(user.tenant_id) if getattr(user, "tenant_id", None) else None,
            user_id=str(user.id),
        )
    except Exception:
        pass

    workspaces = await workspace_service.list_for_user(user_id=str(user.id), db=db)
    if not workspaces:
        default_ws = await workspace_service.create(user_id=str(user.id), name="Default Workspace", db=db)
        workspaces = [default_ws]

    # Query tenant & onboarding BEFORE commit(): commit() drops transaction-scoped
    # RLS GUCs (is_local=true), so post-commit reads return 0 rows on PG FORCE RLS.
    enterprise_enabled = False
    tenant_id = getattr(user, "tenant_id", None)
    tenant = None
    if tenant_id:
        tenant = await db.get(Tenant, tenant_id)
        if tenant is not None:
            plan = (tenant.plan or "").strip().lower()
            features = [str(f).strip().lower() for f in (tenant.features or [])]
            enterprise_enabled = plan == "enterprise" or "enterprise" in features

    # First-login routing fact. Computed from the enrollment row the identity
    # response already needs; no row is created here, so a read cannot enrol
    # anyone. Accounts predating onboarding have no row and stay grandfathered.
    onboarding_row = (
        await db.execute(
            select(OnboardingState).where(OnboardingState.user_id == user.id)
        )
    ).scalar_one_or_none()
    if onboarding_row is None:
        # No enrollment row: the account predates onboarding. It is neither
        # required to onboard nor mid-onboarding, so it reads as complete.
        onboarding_required = False
        onboarding_completed = True
    else:
        onboarding_required = not onboarding_row.is_completed
        onboarding_completed = onboarding_row.is_completed

    await db.commit()

    return MeResponse(
        user=user,
        workspaces=workspaces,
        capabilities=MeCapabilities(enterprise=enterprise_enabled),
        tenant_id=tenant_id,
        tenant_slug=tenant.slug if tenant is not None else None,
        tenant_kind=tenant.kind if tenant is not None else None,
        onboarding_required=onboarding_required,
        onboarding_completed=onboarding_completed,
    )


from datetime import UTC

from pydantic import BaseModel


class SSOTokenRequest(BaseModel):
    token: str


@router.post("/sso/{provider}", response_model=AuthResponse)
async def sso_token_login(
    provider: str,
    dto: SSOTokenRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    request: Request = None,
):
    from sqlalchemy import select

    from ..models.schema import User

    provider_config = settings.sso_providers.get(provider)
    if not provider_config:
        raise HTTPException(status_code=400, detail=f"Unsupported SSO provider: {provider}")

    sso = get_sso_provider(provider, SSOConfig(**provider_config))
    payload = await sso.validate_token(dto.token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid SSO token")

    email = payload.get("email") or payload.get("preferred_username") or payload.get("upn")
    if not email:
        raise HTTPException(status_code=401, detail="Email not provided by SSO provider")

    try:
        from sqlalchemy import func, text
        await db.execute(
            text("SELECT set_config('app.lookup_email', :email, true)"),
            {"email": str(email).strip().lower()},
        )
    except Exception:
        pass

    result = await db.execute(select(User).where(func.lower(User.email) == str(email).strip().lower()))
    user = result.scalar_one_or_none()

    if not user:
        display_name = payload.get("name") or payload.get("preferred_username") or email.split("@")[0]
        user = User(
            email=email,
            display_name=display_name,
            auth_provider=provider,
        )
        db.add(user)
        await db.flush()
        await db.refresh(user)

    if user.status != "ACTIVE":
        raise HTTPException(status_code=403, detail="Account is not active")

    # Federated login must not skip the MFA challenge: calling issue_token here
    # issued a full token pair to any TOTP-enrolled user who signed in with an
    # SSO assertion.
    result = await auth_service.issue_login_response(
        db,
        user,
        user_agent=request.headers.get("user-agent") if request else None,
        ip_address=request.client.host if request and request.client else None,
    )
    return _deliver_credentials(result, request, response)


@router.get("/sso/{provider}")
async def sso_login(provider: str, redirect_uri: str = Query(...), request: Request = None):
    provider_config = settings.sso_providers.get(provider)
    if not provider_config:
        raise HTTPException(status_code=400, detail=f"Unsupported SSO provider: {provider}")

    _validate_sso_redirect_uri(redirect_uri, request, provider_config)
    sso = get_sso_provider(provider, SSOConfig(**provider_config))
    state = secrets.token_urlsafe(32)
    _prune_sso_states()
    _sso_states[state] = (provider, redirect_uri, _time.monotonic() + _SSO_STATE_TTL_SECONDS)
    try:
        from ..middleware.csrf import _get_redis

        r = _get_redis()
        if r is not None:
            import json

            await asyncio.to_thread(
                r.set,
                f"sso_state:{state}",
                json.dumps({"provider": provider, "redirect_uri": redirect_uri}),
                ex=900,
            )
    except Exception as e:
        logger.warning("SSO state Redis cache error: %s", e)
    auth_url = await sso.get_auth_url(redirect_uri, state)
    return {"auth_url": auth_url, "state": state}


@router.get("/sso/{provider}/callback")
async def sso_callback(
    provider: str,
    code: str = Query(...),
    state: str = Query(...),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
    response: Response = None,
):
    from sqlalchemy import select

    from ..models.schema import User

    stored = _sso_states.pop(state, None)
    if stored is None:
        try:
            from ..middleware.csrf import _get_redis

            r = _get_redis()
            if r is not None:
                import json

                raw = await asyncio.to_thread(r.get, f"sso_state:{state}")
                if raw:
                    await asyncio.to_thread(r.delete, f"sso_state:{state}")
                    data = json.loads(raw)
                    stored = (data["provider"], data["redirect_uri"])
        except Exception as e:
            logger.warning("SSO state Redis fetch error: %s", e)

    if stored is None:
        raise HTTPException(status_code=400, detail="Invalid or expired SSO state")
    if isinstance(stored, tuple) and len(stored) >= 3:
        expected_provider, original_redirect_uri, expires_at = stored[0], stored[1], stored[2]
        if _time.monotonic() >= expires_at:
            raise HTTPException(status_code=400, detail="Invalid or expired SSO state")
    elif isinstance(stored, tuple):
        expected_provider, original_redirect_uri = stored[0], stored[1]
    else:
        expected_provider, original_redirect_uri = stored, None

    if expected_provider != provider:
        raise HTTPException(status_code=400, detail="Provider mismatch in SSO state")

    provider_config = settings.sso_providers.get(provider)
    if not provider_config:
        raise HTTPException(status_code=400, detail=f"Unsupported SSO provider: {provider}")

    redirect_uri = original_redirect_uri or str(request.url_for("sso_callback", provider=provider))
    sso = get_sso_provider(provider, SSOConfig(**provider_config))
    id_token = await sso.exchange_code(code, redirect_uri)
    if not id_token:
        raise HTTPException(status_code=401, detail="Failed to exchange authorization code")

    payload = await sso.validate_token(id_token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid ID token")

    email = payload.get("email") or payload.get("preferred_username") or payload.get("upn")
    if not email:
        raise HTTPException(status_code=401, detail="Email not provided by SSO provider")

    payload.get("sub")
    try:
        from sqlalchemy import func, text
        await db.execute(
            text("SELECT set_config('app.lookup_email', :email, true)"),
            {"email": str(email).strip().lower()},
        )
    except Exception:
        pass

    result = await db.execute(select(User).where(func.lower(User.email) == str(email).strip().lower()))
    user = result.scalar_one_or_none()

    if not user:
        from ..models.schema import Tenant, Workspace

        display_name = payload.get("name") or payload.get("preferred_username") or email.split("@")[0]
        tenant = None
        try:
            tenant_res = await db.execute(select(Tenant).where(Tenant.slug == "default"))
            tenant = tenant_res.scalar_one_or_none()
            if not tenant:
                tenant = Tenant(name="Default", slug="default")
                db.add(tenant)
                await db.flush()
        except Exception:
            tenant = None

        user = User(
            email=email,
            display_name=display_name,
            auth_provider=provider,
            tenant_id=tenant.id if tenant else None,
        )
        db.add(user)
        await db.flush()

        # OP-RLS-01: establish RLS context for workspace creation under PostgreSQL
        try:
            from sqlalchemy import text as _text

            if getattr(user, "tenant_id", None):
                await db.execute(
                    _text("SELECT set_config('app.tenant_id', :v, true)"),
                    {"v": str(user.tenant_id)},
                )
            await db.execute(
                _text("SELECT set_config('app.user_id', :v, true)"),
                {"v": str(user.id)},
            )
        except Exception:
            pass

        workspace = Workspace(
            user_id=user.id,
            name=f"{display_name}'s Workspace",
        )
        db.add(workspace)
        await db.flush()
        await db.refresh(user)
    else:
        # Ensure existing user has at least one workspace
        from ..models.schema import Workspace
        ws_check = await db.execute(
            select(Workspace).where(Workspace.user_id == user.id).limit(1)
        )
        if not ws_check.scalar_one_or_none():
            try:
                from sqlalchemy import text as _text
                if getattr(user, "tenant_id", None):
                    await db.execute(
                        _text("SELECT set_config('app.tenant_id', :v, true)"),
                        {"v": str(user.tenant_id)},
                    )
                await db.execute(
                    _text("SELECT set_config('app.user_id', :v, true)"),
                    {"v": str(user.id)},
                )
                dname = user.display_name or (payload.get("name") if payload else None) or user.email.split("@")[0]
                ws = Workspace(
                    user_id=user.id,
                    name=f"{dname}'s Workspace",
                )
                db.add(ws)
                await db.flush()
            except Exception as e:
                logger.warning("Failed to create default workspace for existing user %s: %s", user.id, e)

    if user.status != "ACTIVE":
        raise HTTPException(status_code=403, detail="Account is not active")

    await db.commit()

    # Same reasoning as the SSO handler: SAML assertions must not bypass MFA.
    result = await auth_service.issue_login_response(
        db,
        user,
        user_agent=request.headers.get("user-agent") if request else None,
        ip_address=request.client.host if request and request.client else None,
    )
    return _deliver_credentials(result, request, response)


@router.get('/saml/metadata')
async def saml_sp_metadata(request: Request):
    """SAML 2.0 Service Provider Metadata endpoint.

    Returns standard XML metadata for Okta, Azure AD, Ping, and other enterprise IdPs.
    """
    saml_cfg = settings.sso_providers.get('saml', {})
    base_url = saml_cfg.get('sp_base_url') or str(request.base_url).rstrip('/')
    entity_id = saml_cfg.get('sp_entity_id') or f"{base_url}/api/v1/auth/saml/metadata"
    acs_url = f"{base_url}/api/v1/auth/saml/callback"

    metadata_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata" entityID={_xml_quoteattr(entity_id)}>
  <md:SPSSODescriptor AuthnRequestsSigned="false" WantAssertionsSigned="true" protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">
    <md:NameIDFormat>urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress</md:NameIDFormat>
    <md:AssertionConsumerService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" Location={_xml_quoteattr(acs_url)} index="1" isDefault="true"/>
  </md:SPSSODescriptor>
</md:EntityDescriptor>"""
    return Response(content=metadata_xml.strip(), media_type="application/xml")


@router.get('/saml/login')
async def saml_login(
    request: Request,
    redirect_url: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Initiate SAML 2.0 Single Sign-On.

    Generates a one-time AuthnRequest, persists its id with the server-held
    RelayState, and redirects to the configured enterprise IdP SSO URL.
    """
    import base64
    import os
    import urllib.parse
    import zlib
    from datetime import datetime

    saml_cfg = settings.sso_providers.get('saml', {})
    idp_sso_url = saml_cfg.get('idp_sso_url') or os.environ.get('SAML_IDP_SSO_URL')
    if not idp_sso_url:
        raise HTTPException(
            status_code=503,
            detail="SAML IdP not provisioned: SAML_IDP_SSO_URL is not configured",
        )

    base_url = saml_cfg.get('sp_base_url') or str(request.base_url).rstrip('/')
    sp_entity_id = saml_cfg.get('sp_entity_id') or f"{base_url}/api/v1/auth/saml/metadata"
    acs_url = f"{base_url}/api/v1/auth/saml/callback"
    relay_state = validate_relay_state(redirect_url)
    req_id, _expires_at = await saml_request_cache.issue(
        db, relay_state=relay_state
    )
    issue_instant = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    authn_request = (
        f'<samlp:AuthnRequest xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" '
        f'xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" '
        f'ID={_xml_quoteattr(req_id)} Version="2.0" IssueInstant={_xml_quoteattr(issue_instant)} '
        f'Destination={_xml_quoteattr(idp_sso_url)} AssertionConsumerServiceURL={_xml_quoteattr(acs_url)} '
        f'ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST">'
        f'<saml:Issuer>{_xml_escape(sp_entity_id)}</saml:Issuer>'
        f'<samlp:NameIDPolicy Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress" AllowCreate="true"/>'
        f'</samlp:AuthnRequest>'
    )

    # SAML HTTP-Redirect binding: Deflate -> Base64 -> URL encode
    deflated = zlib.compress(authn_request.encode('utf-8'))[2:-4]
    b64_req = base64.b64encode(deflated).decode('ascii')
    params = {"SAMLRequest": b64_req}
    if relay_state:
        params["RelayState"] = relay_state

    delim = "&" if "?" in idp_sso_url else "?"
    target_url = f"{idp_sso_url}{delim}{urllib.parse.urlencode(params)}"
    return RedirectResponse(url=target_url, status_code=302)


# SAML POST binding (ENT track, F-ENT-05 fix)
@router.post('/saml/callback', response_model=AuthResponse)
async def saml_callback_post(
    request: Request, response: Response, db: AsyncSession = Depends(get_db)
):
    try:
        form = await request.form()
        saml_response = form.get('SAMLResponse')
    except Exception:
        saml_response = None
    if not saml_response:
        try:
            body = await request.json()
            saml_response = body.get('SAMLResponse') or body.get('saml_response') or body.get('token')
        except Exception:
            pass
    if not saml_response:
        raise HTTPException(status_code=400, detail='Missing SAMLResponse')
    from ..services.saml import (
        SAMLProvider,
        parse_response_envelope,
        validate_request_binding,
    )

    saml_cfg = settings.sso_providers.get('saml', {})
    import os
    cert = saml_cfg.get('idp_certificate') or os.environ.get('SAML_IDP_CERTIFICATE') or ''
    issuer = saml_cfg.get('issuer') or saml_cfg.get('expected_issuer') or os.environ.get('SAML_ISSUER') or 'https://idp.example.com'
    allow_unsigned = (
        settings.service_environment == 'local'
        and os.environ.get('SAML_ALLOW_UNSIGNED', '').lower() in ('true', '1')
    )
    # Zero-Trust: fail-closed SAML signatures. Unsigned assertions are strictly rejected unless explicit dev opt-out.
    if not cert and not allow_unsigned:
        raise HTTPException(status_code=503, detail='SAML IdP not provisioned (missing certificate)')
    provider = SAMLProvider(expected_issuer=issuer, idp_certificate=cert, require_signature=not allow_unsigned)

    # 1. Cryptographic validation first. Nothing is consumed on a bad
    #    signature, so an attacker cannot burn a legitimate request id.
    try:
        envelope = parse_response_envelope(saml_response)
        info = provider.validate_assertion(envelope.assertion)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=401, detail=f'SAML validation failed: {e}')

    # 2. Bind the signed assertion to a request this SP issued. The canonical
    #    id comes from SubjectConfirmationData (covered by the signature).
    base_url = saml_cfg.get('sp_base_url') or str(request.base_url).rstrip('/')
    acs_url = f"{base_url}/api/v1/auth/saml/callback"
    try:
        bound_request_id = validate_request_binding(
            envelope, expected_destination=acs_url
        )
    except Exception as e:
        raise ApiError('saml_request_invalid', f'SAML request binding failed: {e}')

    # 3. Consume exactly once. Unknown/expired is 400; already consumed is 401.
    cached = await saml_request_cache.consume(db, bound_request_id)

    email = info.get('email') or info.get('name_id')
    if not email:
        raise HTTPException(status_code=401, detail='SAML assertion missing email')

    # 4. Resolve the tenant before any identity is created. A new identity is
    #    provisioned inside that tenant; a collision with another tenant is a
    #    hard denial rather than an email-based link.
    from ..services.saml_identity import resolve_identity

    identity = await resolve_identity(
        db,
        config=saml_cfg,
        email=str(email),
        display_name=info.get('name') or None,
    )
    user = identity.user
    if user.status != 'ACTIVE':
        raise HTTPException(status_code=403, detail='Account is not active')

    if cached.relay_state:
        # Server-held value; the callback's own RelayState parameter is never
        # trusted for the redirect target.
        response.headers['X-SAML-Relay-State'] = cached.relay_state

    return await auth_service.issue_login_response(
        db,
        user,
        user_agent=request.headers.get("user-agent") if request else None,
        ip_address=request.client.host if request and request.client else None,
    )


@router.post("/mfa/setup", response_model=MfaSetupResponse)
async def setup_mfa(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    user_id = current_user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return await auth_service.setup_mfa(user_id=user_id, db=db)


@router.post("/mfa/enable")
async def enable_mfa(
    dto: MfaVerifyRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    user_id = current_user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return await auth_service.verify_mfa_and_enable(user_id=user_id, code=dto.code, db=db)


@router.post("/mfa/verify", response_model=AuthResponse)
@rate_limit(max_requests=10, window_seconds=60)
async def verify_mfa_login(
    dto: MfaVerifyRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    if not dto.mfa_token:
        raise HTTPException(status_code=400, detail="mfa_token is required")
    user_agent = request.headers.get("user-agent")
    ip_address = request.client.host if request.client else None
    result = await auth_service.verify_mfa_login(
        mfa_token=dto.mfa_token,
        code=dto.code,
        user_agent=user_agent,
        ip_address=ip_address,
        db=db,
    )
    return _deliver_credentials(result, request, response)

