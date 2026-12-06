"""Stable error-code registry and product error envelope (A0.2).

Every 4xx/5xx body carries one envelope with a **string** ``error.code``.
The code is the contract; the HTTP status is data. Codes are registered here
and documented in ``docs/backend/Error-Codes.md`` — an endpoint may not invent
one ad hoc.

Backward compatibility: the legacy ``detail`` key is still emitted by the
handlers, and ``error.message`` remains human-readable. SCIM is the one
exception: RFC 7644 clients get the RFC body (see ``services/scim.py``).
"""

from dataclasses import dataclass

from fastapi import HTTPException

#: Base URI for stable machine-readable error types (RFC 7807 ``type``).
ERROR_TYPE_BASE = "https://api.vaeloom.app/errors"

#: Public documentation root for error codes.
ERROR_DOCS_BASE = "https://docs.vaeloom.dev/errors"


@dataclass(frozen=True)
class ErrorSpec:
    status: int
    title: str
    docs_slug: str | None = None

    @property
    def docs_url(self) -> str:
        return f"{ERROR_DOCS_BASE}/{self.docs_slug or 'unknown'}"


#: The registry. Keep this in lockstep with docs/backend/Error-Codes.md.
ERROR_REGISTRY: dict[str, ErrorSpec] = {
    # Generic status defaults — every status has a stable code so a handler
    # that only knows the status still emits a string code.
    "bad_request": ErrorSpec(400, "Bad Request"),
    "unauthorized": ErrorSpec(401, "Unauthorized"),
    "forbidden": ErrorSpec(403, "Forbidden"),
    "not_found": ErrorSpec(404, "Not Found"),
    "method_not_allowed": ErrorSpec(405, "Method Not Allowed"),
    "conflict": ErrorSpec(409, "Conflict"),
    "gone": ErrorSpec(410, "Gone"),
    "payload_too_large": ErrorSpec(413, "Payload Too Large"),
    "unsupported_media_type": ErrorSpec(415, "Unsupported Media Type"),
    "validation_error": ErrorSpec(422, "Validation Error"),
    "locked": ErrorSpec(423, "Locked"),
    "rate_limited": ErrorSpec(429, "Too Many Requests"),
    "internal_error": ErrorSpec(500, "Internal Server Error"),
    "bad_gateway": ErrorSpec(502, "Bad Gateway"),
    "service_unavailable": ErrorSpec(503, "Service Unavailable"),
    "gateway_timeout": ErrorSpec(504, "Gateway Timeout"),
    # Product codes. Add here and to docs/backend/Error-Codes.md together.
    "invalid_credentials": ErrorSpec(401, "Invalid credentials"),
    "email_verification_required": ErrorSpec(403, "Email verification required"),
    "mfa_required": ErrorSpec(401, "MFA required"),
    "step_up_required": ErrorSpec(403, "Step-up authentication required"),
    "upgrade_required": ErrorSpec(403, "Plan upgrade required"),
    "tenant_suspended": ErrorSpec(403, "Tenant suspended"),
    "tenant_not_found": ErrorSpec(404, "Tenant not found"),
    "tenant_mismatch": ErrorSpec(403, "Tenant mismatch"),
    "session_limit_reached": ErrorSpec(409, "Session limit reached"),
    "invitation_invalid": ErrorSpec(400, "Invitation invalid or expired"),
    "invitation_not_found": ErrorSpec(404, "Invitation not found"),
    "invitation_email_mismatch": ErrorSpec(403, "Invitation belongs to another account"),
    "invitation_tenant_mismatch": ErrorSpec(403, "Invitation belongs to another tenant"),
    "invitation_already_pending": ErrorSpec(409, "Invitation already pending"),
    "already_member": ErrorSpec(409, "User is already a workspace member"),
    "invalid_role": ErrorSpec(400, "Role is not assignable"),
    "saml_replay_detected": ErrorSpec(401, "SAML assertion replay detected"),
    "saml_request_invalid": ErrorSpec(400, "SAML request invalid or expired"),
    "sso_not_provisioned": ErrorSpec(503, "SSO is not provisioned for this tenant"),
    "sso_domain_not_verified": ErrorSpec(403, "Email domain is not verified for this tenant"),
    "identity_belongs_to_another_tenant": ErrorSpec(
        403, "Identity belongs to another tenant"
    ),
    "scim_token_forbidden": ErrorSpec(403, "SCIM token minting forbidden"),
}


def get_error_spec(code: str) -> ErrorSpec:
    """Return the registered spec, or a safe generic 500 for unknown codes."""
    return ERROR_REGISTRY.get(code, ErrorSpec(500, "Internal Server Error"))


#: Status → the generic code used when a raise site does not name one.
_STATUS_DEFAULT_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    410: "gone",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    423: "locked",
    429: "rate_limited",
    500: "internal_error",
    502: "bad_gateway",
    503: "service_unavailable",
    504: "gateway_timeout",
}


def default_code_for_status(status_code: int) -> str:
    return _STATUS_DEFAULT_CODES.get(
        status_code, "internal_error" if status_code >= 500 else "bad_request"
    )


def docs_url_for(code: str) -> str:
    spec = get_error_spec(code)
    return f"{ERROR_DOCS_BASE}/{spec.docs_slug or code}"


class ApiError(HTTPException):
    """HTTPException carrying a registered string code and typed details."""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        details: object = None,
        status_code: int | None = None,
        headers: dict | None = None,
    ) -> None:
        spec = get_error_spec(code)
        super().__init__(
            status_code=status_code or spec.status,
            detail=message or spec.title,
            headers=headers,
        )
        self.code = code
        self.details = details
