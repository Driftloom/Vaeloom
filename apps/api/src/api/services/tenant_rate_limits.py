"""Per-tenant rate-limit quotas (A6).

Two budgets apply to every tenant-scoped request:

* a **user** budget (``rl:{tenant}:user:{id}``) — one member cannot consume the
  tenant's whole capacity;
* a **tenant** budget (``rl:{tenant}:tenant``) — the aggregate ceiling for the
  plan.

The numbers come from the tenant's plan, and a tenant can override them with
its own entitlements (``tenant.settings["rate_limits"]``), which is how a
contracted enterprise limit is expressed without a code change.

The defaults are deliberately generous: this is a blast-radius control (one
member, one tenant), not a substitute for the per-route limiter. The tighter
of the two always wins, so a plan limit above the platform default does not
raise the platform limit.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Plan → (per-user requests/minute, tenant requests/minute).
DEFAULT_PLAN_QUOTAS: dict[str, dict[str, int]] = {
    "free": {"per_user_per_minute": 120, "tenant_per_minute": 1_200},
    "starter": {"per_user_per_minute": 300, "tenant_per_minute": 3_000},
    "pro": {"per_user_per_minute": 600, "tenant_per_minute": 6_000},
    "enterprise": {"per_user_per_minute": 3_000, "tenant_per_minute": 30_000},
}

#: Used when the tenant's plan is unknown. Conservative but not hostile: the
#: point of the limiter is to bound one member, not to break a paying tenant
#: because its plan string was renamed.
FALLBACK_PLAN = "free"


@dataclass(frozen=True)
class TenantRateQuota:
    per_user: int
    per_tenant: int
    window_seconds: int = 60
    source: str = "plan"

    @property
    def scope_limit(self) -> int:
        """The budget that applies to one caller (user, IP, or API key)."""
        return self.per_user


def _coerce(value: object, fallback: int) -> int:
    try:
        parsed = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback
    if parsed <= 0:
        return fallback
    return parsed


def resolve_quota(
    plan: str | None,
    tenant_settings: object = None,
    *,
    window_seconds: int = 60,
) -> TenantRateQuota:
    """Resolve the quota for a tenant from its plan and entitlements.

    ``tenant_settings["rate_limits"]`` accepts ``per_user_per_minute`` and
    ``tenant_per_minute``. An entitlement can lower or raise the plan value;
    the platform's per-route limiter still applies on top, so raising it here
    never lifts the global ceiling.
    """
    plan_key = (plan or "").strip().lower()
    defaults = DEFAULT_PLAN_QUOTAS.get(plan_key, DEFAULT_PLAN_QUOTAS[FALLBACK_PLAN])
    per_user = defaults["per_user_per_minute"]
    per_tenant = defaults["tenant_per_minute"]
    source = "plan" if plan_key in DEFAULT_PLAN_QUOTAS else "fallback"

    overrides = {}
    if isinstance(tenant_settings, dict):
        candidate = tenant_settings.get("rate_limits")
        if isinstance(candidate, dict):
            overrides = candidate

    if overrides:
        per_user = _coerce(
            overrides.get("per_user_per_minute", overrides.get("per_user")), per_user
        )
        per_tenant = _coerce(
            overrides.get("tenant_per_minute", overrides.get("per_tenant")), per_tenant
        )
        source = "entitlement"

    return TenantRateQuota(
        per_user=per_user,
        per_tenant=per_tenant,
        window_seconds=window_seconds,
        source=source,
    )
