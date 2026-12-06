from fastapi import Depends, HTTPException

from ..dependencies import ROLE_HIERARCHY as ROLE_HIERARCHY
from ..dependencies import get_current_user, get_membership_roles
from ..dependencies import require_role as require_role  # single source of truth (hierarchical)
from ..roles import normalize_role

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "viewer": {"workspace:read"},
    "member": {"workspace:read"},
    "editor": {"workspace:read", "workspace:write"},
    "admin": {"workspace:read", "workspace:write", "workspace:delete", "workspace:manage_members", "workspace:manage_billing"},
    "owner": {"workspace:read", "workspace:write", "workspace:delete", "workspace:manage_members", "workspace:manage_billing"},
}


def require_permission(permission: str):
    async def _check(
        current_user: dict | None = Depends(get_current_user),
        user_roles: list[str] = Depends(get_membership_roles),
    ):
        if not current_user:
            raise HTTPException(status_code=401, detail="Not authenticated")
        for role in user_roles:
            normalized = normalize_role(role)
            if normalized and permission in ROLE_PERMISSIONS.get(normalized, set()):
                return current_user
        raise HTTPException(status_code=403, detail=f"Requires permission: {permission}")

    return _check
