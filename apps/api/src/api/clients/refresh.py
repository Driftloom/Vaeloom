"""OAuth refresh-token rotation capture and persistence.

Google does not rotate refresh tokens by default. This module is deliberately
defensive rather than a fix for a live failure: if a provider (or a customer's
Google Workspace configuration) *does* return a replacement refresh token, the
old one is normally invalidated at the same moment. Dropping the replacement
silently loses the credential, so every refreshing client captures it and
best-effort persists it on the workspace connector.

Persistence also gives ``connectors.refresh_token_rotated_at`` a writer. The
column existed by design and nothing wrote it before this module.
"""

import logging

logger = logging.getLogger(__name__)


def capture_rotated_token(payload: dict, current: str) -> str:
    """Return the provider's replacement refresh token, or ``current``.

    An absent or empty ``refresh_token`` means the provider did not rotate.
    Keeping the current value is the only safe answer. Pure, no I/O.
    """
    return payload.get("refresh_token") or current


async def persist_rotated_token(
    workspace_id: str | None,
    connector_types: tuple[str, ...],
    token: str,
) -> bool:
    """Best-effort store of a rotated refresh token on the workspace connector.

    Returns ``False`` — never raises — when there is nothing to store, no
    workspace to scope it to, no matching connector row, or the store itself
    fails. A refresh that already succeeded must not fail because persistence
    did. A dropped credential is worth a warning, hence ``logger.warning``.
    """
    if not workspace_id or not token:
        return False
    try:
        # Imported lazily, like the existing clients' ``for_workspace``
        # helpers, so importing this module cannot create an import cycle.
        import uuid
        from datetime import UTC, datetime

        from sqlalchemy import select

        from api.database import scoped_session
        from api.models.schema import Connector
        from api.services.encryption import encrypt_value

        async with scoped_session(workspace_id=workspace_id, require=False) as db:
            result = await db.execute(
                select(Connector)
                .where(
                    Connector.workspace_id == uuid.UUID(str(workspace_id)),
                    Connector.type.in_(connector_types),
                )
                .limit(1)
            )
            connector = result.scalar_one_or_none()
            if not connector:
                return False
            connector.token_ref = encrypt_value(token)
            connector.refresh_token_rotated_at = datetime.now(UTC)
            await db.commit()
            return True
    except Exception as exc:
        logger.warning(
            "Could not persist rotated OAuth refresh token for workspace %s: %s",
            workspace_id,
            exc,
        )
        return False
