import ipaddress
import logging

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from ..config import settings
from ..utils.path_redaction import safe_request_path

logger = logging.getLogger(__name__)


def _parse_allowlist(raw: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks = []
    for entry in raw.split(","):
        entry = entry.strip()
        if entry:
            try:
                networks.append(ipaddress.ip_network(entry, strict=False))
            except ValueError as e:
                logger.warning("Invalid CIDR in IP_ALLOWLIST: %s — %s", entry, e)
    return networks


ALLOWLIST_BYPASS_PATHS = frozenset({
    "/health",
    "/health/ready",
    "/health/startup",
    "/metrics",
    "/docs",
    "/openapi.json",
    "/redoc",
})
# Zero-trust: auth endpoints are NOT bypassed. When the allowlist is enabled,
# brute-force from a blocked IP must fail — including signup/login/refresh/SSO.
ALLOWLIST_BYPASS_PREFIXES = frozenset()


class IPAllowlistMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, allowlist_raw: str | None = None):
        super().__init__(app)
        raw = allowlist_raw if allowlist_raw is not None else getattr(settings, "ip_allowlist", "")
        self.allowlist = _parse_allowlist(raw) if raw else []

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if path in ALLOWLIST_BYPASS_PATHS:
            return await call_next(request)
        for prefix in ALLOWLIST_BYPASS_PREFIXES:
            if path.startswith(prefix):
                return await call_next(request)
        if not self.allowlist:
            return await call_next(request)

        client_ip = self._resolve_client_ip(request)
        if client_ip and self._is_allowed(client_ip):
            return await call_next(request)

        logger.warning("IP not allowlisted: %s (path=%s)", client_ip, safe_request_path(request))
        from .exception_handler import denial as _denial

        return _denial(
            403,
            "Access denied: IP not allowlisted",
            request,
            headers={"X-IP-Allowlist": "denied"},
        )

    def _resolve_client_ip(self, request: Request) -> str | None:
        peer = request.client.host if request.client else None
        trusted_raw = getattr(settings, "trusted_proxies", "")
        trusted_nets = _parse_allowlist(trusted_raw) if trusted_raw else []
        # Only trust X-Forwarded-For when the immediate peer is a configured
        # trusted proxy. Otherwise an attacker could spoof it to bypass the
        # IP allowlist (FIND-SEC-008).
        if peer and trusted_nets and self._ip_in_networks(peer, trusted_nets):
            forwarded = request.headers.get("X-Forwarded-For")
            if forwarded:
                return forwarded.split(",")[0].strip()
        return peer

    def _ip_in_networks(self, ip: str, nets: list) -> bool:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        return any(addr in net for net in nets)

    def _is_allowed(self, client_ip: str) -> bool:
        try:
            addr = ipaddress.ip_address(client_ip)
        except ValueError:
            return False
        return any(addr in net for net in self.allowlist)
