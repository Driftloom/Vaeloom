"""One-time SAML request cache (A3).

``/auth/saml/login`` issues a request id and persists it; ``/auth/saml/callback``
requires the IdP to echo that id in ``InResponseTo`` and consumes the row with a
conditional update. A row can be consumed exactly once, which closes the replay
window that exists for the whole lifetime of a signed assertion otherwise.

The row is scoped by ``app.lookup_saml_request_id`` under RLS. That GUC is set
in the same transaction as the read/update, so a session that does not name a
request id sees nothing.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..errors import ApiError
from ..models.schema import SamlRequestCache

#: How long an AuthnRequest remains acceptable. Long enough for a user to
#: authenticate at the IdP, short enough that an abandoned request cannot be
#: revived much later.
DEFAULT_TTL_SECONDS = 600

#: Relative paths are allowed; absolute URLs are only echoed if they are same
#: origin. ``RelayState`` is client-controlled and must never become an open
#: redirect.
MAX_RELAY_STATE_LENGTH = 2048


def validate_relay_state(value: str | None) -> str | None:
    """Reject unsafe ``RelayState`` values at issue time.

    Only a relative path (``/...`` but not protocol-relative ``//...``) or an
    explicit http(s) URL is accepted. The callback never trusts a fresh
    ``RelayState``: it returns the value stored here.
    """
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    if len(value) > MAX_RELAY_STATE_LENGTH:
        raise ApiError("saml_request_invalid", "RelayState is too long")
    if value.startswith("//") or value.startswith("/\\"):
        raise ApiError("saml_request_invalid", "RelayState cannot be protocol-relative")
    if value.startswith("/"):
        return value
    if value.startswith(("https://", "http://")):
        return value
    raise ApiError("saml_request_invalid", "RelayState must be a relative path or URL")


class SamlRequestCacheService:
    async def issue(
        self,
        db: AsyncSession,
        *,
        tenant_id: object | None = None,
        relay_state: str | None = None,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> tuple[str, datetime]:
        request_id = f"id_{secrets.token_urlsafe(24)}"
        expires_at = datetime.now(UTC) + timedelta(seconds=ttl_seconds)
        await self._set_guc(db, "app.lookup_saml_request_id", request_id)
        db.add(
            SamlRequestCache(
                request_id=request_id,
                tenant_id=tenant_id,
                relay_state=relay_state,
                expires_at=expires_at,
            )
        )
        await db.flush()
        return request_id, expires_at

    async def consume(self, db: AsyncSession, request_id: str) -> SamlRequestCache:
        """Atomically consume a request id or raise the matching ApiError.

        Unknown and expired ids are ``400 saml_request_invalid``; an id that was
        already consumed is ``401 saml_replay_detected`` so the two conditions
        are distinguishable in audit data without telling the caller which
        tokens exist.
        """
        if not request_id or not request_id.strip():
            raise ApiError("saml_request_invalid", "SAML Response is missing InResponseTo")
        request_id = request_id.strip()

        await self._set_guc(db, "app.lookup_saml_request_id", request_id)
        row = (
            await db.execute(
                select(SamlRequestCache).where(SamlRequestCache.request_id == request_id)
            )
        ).scalar_one_or_none()
        if row is None:
            raise ApiError("saml_request_invalid", "SAML request is unknown or has expired")
        if row.consumed_at is not None:
            raise ApiError("saml_replay_detected", "SAML response has already been used")

        expires_at = row.expires_at
        if expires_at is not None and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at is None or expires_at <= datetime.now(UTC):
            raise ApiError("saml_request_invalid", "SAML request has expired")

        consumed = await db.execute(
            update(SamlRequestCache)
            .where(
                SamlRequestCache.request_id == request_id,
                SamlRequestCache.consumed_at.is_(None),
            )
            .values(consumed_at=datetime.now(UTC))
            .execution_options(synchronize_session=False)
        )
        if consumed.rowcount != 1:
            raise ApiError("saml_replay_detected", "SAML response has already been used")

        await db.refresh(row)
        return row

    @staticmethod
    async def _set_guc(db: AsyncSession, name: str, value: str) -> None:
        await db.execute(
            text("SELECT set_config(:name, :value, true)"),
            {"name": name, "value": value},
        )


saml_request_cache = SamlRequestCacheService()
