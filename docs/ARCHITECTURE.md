# Vaeloom Architecture Index

> **Purpose:** Pointer index — the authoritative design content lives in the
> files below, not here. **Last updated:** 2026-09-15

## System Views (C4)

| Level                | Document                                                                                                                 |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| Context + Container  | [C4 Architecture](architecture/C4-Architecture.md)                                                                       |
| Component            | [Service Architecture](architecture/Service-Architecture.md), [Microservices](architecture/Microservices.md)             |
| Code-adjacent detail | [Low Level Design](architecture/High-Level-Design.md) (HLD) → [Low Level Design](architecture/Low-Level-Design.md) (LLD) |

Start with [System Design](architecture/System-Design.md) for the high-level
overview (6-layer MVP + 8-layer Enterprise overlay).

## Design Records

| Document                                                                                                                                 | Covers                                 |
| ---------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------- |
| [High Level Design](architecture/High-Level-Design.md)                                                                                   | Component breakdown                    |
| [Low Level Design](architecture/Low-Level-Design.md)                                                                                     | Detailed specifications                |
| [Data Flow](architecture/Data-Flow.md)                                                                                                   | Data flow across services              |
| [Event Architecture](architecture/Event-Architecture.md) / [Event Flow](architecture/Event-Flow.md)                                      | Transactional outbox (`ADR-045`) and SSE streams |
| [Caching](architecture/Caching.md), [Queue](architecture/Queue.md), [Search](architecture/Search.md), [Storage](architecture/Storage.md) | Cross-cutting infrastructure           |
| [Scalability](architecture/Scalability.md), [Performance](architecture/Performance.md)                                                   | Scaling strategy, targets              |
| [Infrastructure](architecture/Infrastructure.md), [Disaster Recovery](architecture/Disaster-Recovery.md)                                 | Infra overview, DR plan                |
| [Architecture Decision Records (ADRs)](adr/README.md)                                                                                    | 48 records, ADR-001..ADR-048           |

## Enterprise Architecture

- [Enterprise dynamic agent architecture](architecture/enterprise-dynamic-agent-architecture.md)
  — capability and agent scaling design
- [Multi-tenancy ADR](adr/ADR-013-multi-tenancy.md) and
  [tenant cells ADR](adr/ADR-040-tenant-cells-control-plane.md) — tenant model,
  cell control plane
- [RLS service-policy exposure](security/RLS-SERVICE-POLICY-EXPOSURE.md) — which
  tables still rely on app-layer scoping
- [Enterprise admin design system](design-system/27-enterprise-admin.md) and
  [implementation plan](Implementation/enterprise-dynamic-implementation-plan.md)
- [Local enterprise profile](enterprise/Local-Enterprise-Profile.md) — run the
  enterprise routers and a local Keycloak SAML IdP
- Backend enforcement views:
  [Backend Architecture](backend/Backend-Architecture.md),
  [API Architecture](backend/API-Architecture.md),
  [Security overview](security/README.md)

## How to Navigate

```mermaid
graph LR
  SYS["System Design"]--> C4["C4 Architecture"]
  SYS--> HLD["High Level Design"]
  HLD--> LLD["Low Level Design"]
  C4--> SVC["Service Architecture"]
  SVC--> ENT["Enterprise Architecture"]
  ENT--> TEN["Multi-Tenancy (RLS 44 tables)"]
  SYS--> ADR["ADRs (001-048)"]
```

New here? Read [System Design](architecture/System-Design.md), then the
[Glossary](GLOSSARY.md), then the area doc you need. Full category map:
[DOCUMENTATION-MAP](DOCUMENTATION-MAP.md).
