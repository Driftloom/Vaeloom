# Enterprise

> **Purpose:** Entry point for Vaeloom's enterprise surface: tenancy, SSO,
> provisioning, admin, and the design/audit documents that govern them.
> **Status:** Active — several capabilities are implemented and gated, several
> are planned. This index links only to files that exist.

## Start here

| Document | What it covers |
| -------- | -------------- |
| [Local enterprise profile](./Local-Enterprise-Profile.md) | Run `ENTERPRISE_ROUTES_ENABLED=1`, seed a tenant/admin/SCIM token, and exercise a local Keycloak SAML IdP end to end |
| [Modules 01–02 plan](../plans/2026-12-05-modules-01-02-enterprise-auth-tenancy.md) | Current gated delivery plan for authentication, tenancy, and their evidence ledger |
| [Multi-tenancy ADR](../adr/ADR-013-multi-tenancy.md) | Tenant model, workspace scoping, and RLS decisions |
| [SSO / auth ADR](../adr/ADR-018-sso-auth.md) | Federated login decisions |
| [Tenant cells ADR](../adr/ADR-040-tenant-cells-control-plane.md) | Cell-based control plane for tenant isolation at scale |

## Architecture and design

| Document | What it covers |
| -------- | -------------- |
| [Enterprise dynamic agent architecture](../architecture/enterprise-dynamic-agent-architecture.md) | Capability packs, dynamic agents, enterprise scaling |
| [Enterprise admin design system](../design-system/27-enterprise-admin.md) | Admin console surfaces and interaction rules |
| [Enterprise agents](../agents/enterprise/enterprise-agents.md) | Enterprise agent roster and boundaries |
| [Enterprise implementation plan](../Implementation/enterprise-dynamic-implementation-plan.md) | Phased implementation intent |

## Security and audits

| Document | What it covers |
| -------- | -------------- |
| [RLS service-policy exposure](../security/RLS-SERVICE-POLICY-EXPOSURE.md) | Tables that still rely on app-layer scoping, and why |
| [Security overview](../security/README.md) | Security documentation index |
| [Enterprise production readiness](../Audits/enterprise-production-readiness.md) | Readiness audit |
| [Enterprise static architecture audit](../Audits/enterprise-static-architecture-audit.md) | Static architecture findings |
| [Enterprise zero-trust verification](../Audits/enterprise-zero-trust-final-verification.md) | Zero-trust verification record |

## Backend enforcement views

- [Backend architecture](../backend/Backend-Architecture.md)
- [API architecture](../backend/API-Architecture.md)
- [API overview and surface counts](../backend/API-Overview.md)

## What is real today

This section is deliberately short and factual. Update it when behavior
changes; do not let it drift into aspiration.

- **Tenancy.** `TenantContext` and RLS exist. Some tables still carry
  `USING (true)` service policies; the exposure is tracked in
  [RLS-SERVICE-POLICY-EXPOSURE.md](../security/RLS-SERVICE-POLICY-EXPOSURE.md).
- **Roles.** Workspace roles are resolved per request from membership
  (`apps/api/src/api/roles.py`), not from JWT claims.
- **SCIM 2.0.** `/scim/v2/*` is implemented behind
  `ENTERPRISE_ROUTES_ENABLED=1`, with per-tenant hashed tokens minted at
  `POST /scim/tokens` by a tenant admin. SCIM errors use RFC 7644
  `application/scim+json`.
- **SAML 2.0.** The SP metadata/login/callback routes validate signed
  assertions through `services/saml.py` (`signxml`). Replay protection and
  tenant-bound JIT provisioning are not implemented yet.
- **OIDC.** Google and Microsoft providers exist. A generic OIDC provider
  (including Keycloak OIDC) is not supported by the SSO factory.
- **Enterprise routers.** Billing, plugins, analytics, audit, IAM,
  recommendations, webhooks, admin console, SCIM, and feature flags mount only
  with `ENTERPRISE_ROUTES_ENABLED=1`. The committed OpenAPI spec describes that
  full surface (346 paths / 432 operations); the default process mounts 296
  paths.

## Consent model

The consent model is what lets tenant-provisioned accounts coexist with the
promise that a person's memory belongs to them:

- An organization can provision accounts and set policy boundaries.
- An organization **cannot** read individual memory contents without explicit,
  granular, revocable consent.
- Revoking consent reduces future access; it is not retroactive.

## MVP → enterprise trajectory

The enterprise design grows the MVP rather than replacing it:

1. The memory schema is forward-compatible (types are extended by domain packs,
   not by migrations that rewrite existing rows).
2. The agent roster grows; existing agents keep their contracts.
3. Connector shape is consistent (MCP-shaped from day one).
4. Permissions scale from suggest-mode to consent to RBAC.

## Related indexes

- [Documentation home](../README.md)
- [Architecture overview](../ARCHITECTURE.md)
- [ADRs](../adr/README.md)
- [Security](../security/README.md)
- [Design system](../design-system/00-design-system-charter.md)
