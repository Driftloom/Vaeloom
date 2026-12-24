"""Workspace role vocabulary — one enum, one normaliser, one ordering.

Stored roles are lowercase (``owner``/``admin``/``editor``/``member``/
``viewer``). Legacy rows and callers still carry ``ADMIN``/``MEMBER`` casing,
so every authorization decision goes through :func:`normalize_role` instead of
comparing raw strings. An unrecognised value normalises to itself and ranks 0,
which fails closed.

This module deliberately has no imports from ``api`` so both the dependency
layer and services can use it without an import cycle.
"""

from __future__ import annotations

ROLE_ORDER: dict[str, int] = {
    "viewer": 1,
    "member": 2,
    "editor": 3,
    "admin": 4,
    "owner": 5,
}

# Values seen in the wild that map onto the canonical enum. ``lead`` is the
# organization-role spelling of a workspace editor; ``OWNER`` is the workspace
# owner role written by older provisioning code.
ROLE_ALIASES: dict[str, str] = {
    "owner": "owner",
    "admin": "admin",
    "editor": "editor",
    "lead": "editor",
    "member": "member",
    "viewer": "viewer",
}


def normalize_role(value: str | None) -> str | None:
    """Return the canonical lowercase role, or ``None`` for an empty value.

    Unknown values are returned lowercased rather than coerced to a known
    role: they must not accidentally inherit a privilege tier.
    """
    if value is None:
        return None
    key = str(value).strip().lower()
    if not key:
        return None
    return ROLE_ALIASES.get(key, key)


def role_level(value: str | None) -> int:
    """Numeric rank used for minimum-role checks. Unknown roles rank 0."""
    normalized = normalize_role(value)
    if normalized is None:
        return 0
    return ROLE_ORDER.get(normalized, 0)


def has_minimum_role(actual: str | None, minimum: str) -> bool:
    """True when ``actual`` is at least ``minimum`` in the hierarchy."""
    return role_level(actual) >= role_level(minimum)
