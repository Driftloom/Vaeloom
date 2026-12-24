"""Legacy import path for the canonical logging module.

The implementation lives in ``api.infrastructure.logging`` — that module owns
the formatters, the middleware, the request-scoped context vars, and redaction.

This file exists only so existing ``from api.logging import ...`` call sites keep
working. The import below is deliberately **one-way**: ``api.infrastructure.logging``
must never import back from this module. It previously did (the context vars and
``_redact`` lived here), which made the two modules circularly dependent. The old
``except Exception: pass`` around that import swallowed the resulting
``ImportError``, so ``from api.logging import StructuredJsonFormatter`` failed
whenever ``api.infrastructure.logging`` happened to be imported first — the
failure depended on import order, which made it invisible in review.

Do not add implementation here. Re-export from the canonical module instead, and
do not wrap the import in a bare ``except``: a swallowed import error turns a
loud failure into a missing attribute discovered much later.
"""

from api.infrastructure.logging import (
    _REDACT_KEYS,
    CorrelationIDMiddleware,
    PrettyFormatter,
    RequestLoggingMiddleware,
    StructuredJsonFormatter,
    _redact,
    correlation_id_var,
    get_logger,
    setup_logging,
    tenant_id_var,
    user_id_var,
)

__all__ = [
    "CorrelationIDMiddleware",
    "PrettyFormatter",
    "RequestLoggingMiddleware",
    "StructuredJsonFormatter",
    "_REDACT_KEYS",
    "_redact",
    "correlation_id_var",
    "get_logger",
    "setup_logging",
    "tenant_id_var",
    "user_id_var",
]
