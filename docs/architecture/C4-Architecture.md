# C4 Architecture

> **Purpose:** Define Vaeloom's implemented C4 architecture (Context, Container,
> Component, Code/Deployment) strictly aligned with the current monorepo.
> **Status:** ✅ Active (Verified against codebase) **Owner:** Architecture Team
> **Last Updated:** 2026-12-10 **Related ADRs:**
> [`ADR-029`](../adr/ADR-029-c4-model-architecture-documentation.md),
> [`ADR-013`](../adr/ADR-013-multi-tenancy.md),
> [`ADR-045`](../adr/ADR-045-transactional-outbox.md)

## Overview

Vaeloom is built as a **modular monolith backend** (`apps/api`, Python 3.12 /
FastAPI) paired with a **Next.js 15 App Router frontend** (`apps/web`, React 19 /
TypeScript) sharing generated OpenAPI types (`specs/api/openapi.yaml` — 352
paths / 439 operations) and design tokens (`packages/ui-kit`).

Runtime indicators used across diagrams:

- ✅ **OPERATIONAL** — Verified in code and runnable via `pnpm demo` / Docker
- ⚠️ **OPTIONAL / ENV-GATED** — Implemented behind environment flags (e.g.,
  `ENTERPRISE_ROUTES_ENABLED`, Redis cache, SAML)
- 📋 **DEFERRED** — Tracked in [`../../TODOS.md`](../../TODOS.md) with explicit
  activation triggers

## Level 1: System Context

```mermaid
graph TB
  classDef vaeloom fill:#e3f2fd,stroke:#1565c0,color:#000,stroke-width:2px
  classDef actor fill:#e8f5e9,stroke:#2e7d32,color:#000,stroke-width:1.5px
  classDef ext fill:#fff3e0,stroke:#e65100,color:#000,stroke-width:1.5px

  USER["Candidate / Builder<br/>Web browser (72 App Router pages)"]:::actor
  VAEL["Vaeloom Platform ✅<br/>Memory-first AI career OS"]:::vaeloom

  LLM["External LLM & Embedding Providers ⚠️<br/>Gemini / OpenAI / Anthropic / Local fallback"]:::ext
  CONNECTORS["External Ecosystem ⚠️<br/>Gmail OAuth · GitHub · MCP Servers · RapidAPI Jobs"]:::ext
  BROWSER["Headless Chromium (Playwright) ✅<br/>PDF resume compilation & sandboxed job scraping"]:::ext

  USER -->|"HTTPS / REST + SSE"| VAEL
  VAEL -->|"Prompted inference & embeddings"| LLM
  VAEL -->|"Encrypted credentials (Fernet) + URL SSRF guard"| CONNECTORS
  VAEL -->|"HTML -> PDF / Typst twin render"| BROWSER
```

## Level 2: Container Architecture

```mermaid
graph TB
  classDef container fill:#e3f2fd,stroke:#1565c0,color:#000,stroke-width:2px
  classDef data fill:#f3e5f5,stroke:#6a1b9a,color:#000,stroke-width:2px
  classDef opt fill:#f5f5f5,stroke:#616161,color:#000,stroke-dasharray:4 4

  subgraph Client["Browser / Edge"]
    WEB["apps/web ✅<br/>Next.js 15 · React 19 · @vaeloom/ui-kit · SWR"]:::container
  end

  subgraph Backend["Application Tier (Modular Monolith)"]
    API["apps/api ✅<br/>FastAPI · 47 routers · Orchestrator + 30 specialist agent modules"]:::container
    WORKER["api.workers.queue_worker ⚠️<br/>Outbox relay & durable background jobs"]:::opt
  end

  subgraph Persistence["Data & State"]
    PG["PostgreSQL 16 + pgvector ✅ (Prod/CI)<br/>82 migrations · FORCE RLS (139 policies) · HNSW vectors"]:::data
    SQLITE["SQLite demo.db ✅ (pnpm demo local)<br/>Zero-config single-user seeded runtime"]:::data
    REDIS["Redis ⚠️ (Optional)<br/>Rate limiting / cache / token blocklist"]:::opt
  end

  WEB -->|"REST JSON + SSE (/api/v1/*) + double-submit CSRF"| API
  API -->|"Async SQLAlchemy + SET LOCAL app.tenant_id"| PG
  API -->|"Local fallback / pnpm demo"| SQLITE
  API -->|"Transactional write -> outbox_events"| PG
  WORKER -->|"Poll pending outbox rows"| PG
  API -.->|"Optional"| REDIS
```

## Level 3: Component Architecture (`apps/api` & `apps/web`)

```mermaid
graph LR
  classDef sec fill:#ffebee,stroke:#c62828,color:#000
  classDef core fill:#e8f5e9,stroke:#2e7d32,color:#000
  classDef mem fill:#e3f2fd,stroke:#1565c0,color:#000

  subgraph Middleware["Zero-Trust Request Pipeline (apps/api)"]
    M1["CorrelationID & RequestLog ✅"]:::sec
    M2["CORS & BodySize & SecurityHeaders ✅"]:::sec
    M3["PromptInjectionMiddleware ✅"]:::sec
    M4["CSRF Double-Submit + Auth JWT ✅"]:::sec
    M5["TenantMiddleware (app.tenant_id / app.workspace_id) ✅"]:::sec
    M1 --> M2 --> M3 --> M4 --> M5
  end

  subgraph Domain["Agentic & Career Core"]
    ORCH["Orchestrator (router.py / supervisor.py / loop.py) ✅<br/>LoopSafetyTracker + _qa_gate_output"]:::core
    AGENTS["Specialist Agent Handlers ✅<br/>career / resume / job_search / ats / analytics / memory"]:::core
    APPROVAL["Fail-Closed Approval Gate ✅<br/>HMAC payload hash -> HTTP 403 on mismatch"]:::sec
    RESUMES["Document & Resume Compiler ✅<br/>Jinja2 + Typst + Playwright PDF"]:::core
  end

  subgraph Fabric["Memory & Hybrid Retrieval"]
    INGEST["Ingestion Pipeline ✅<br/>Parse -> Quarantine check -> Chunk -> Embed"]:::mem
    MEM["Memory & Knowledge Graph ✅<br/>DocumentChunk + Embedding + Memory + KG nodes/edges"]:::mem
    SEARCH["Hybrid RRF Search ✅<br/>Vector cosine + Lexical search"]:::mem
    INGEST --> MEM --> SEARCH
  end

  M5 --> ORCH
  M5 --> RESUMES
  M5 --> INGEST
  ORCH --> AGENTS
  ORCH --> APPROVAL
  AGENTS --> SEARCH
```

## Monorepo Package Boundaries

Enforced mechanically on every PR by [`scripts/verify_architecture.py`](../../scripts/verify_architecture.py):

| Tier | Paths | Dependency Rule |
| :--- | :--- | :--- |
| Tier 0 — Contracts | `packages/agent-contracts` | Pure Pydantic schemas; zero ORM or framework imports |
| Tier 1 — Policy & Security | `packages/agent-policy`, `packages/agent-security` | May import Tier 0 only |
| Tier 2 — Primitives | `packages/agent-common`, `packages/python-common` | May import Tiers 0–1 only |
| Tier 3 — Capabilities | `packages/agent-memory`, `packages/agent-tools`, `packages/agent-delegation` | Decoupled from SQLAlchemy ORM models |
| Tier 4 — Domain & Connectors | `packages/domain`, `packages/connectors` | Cannot import orchestrator or runtime modules |
| Tier 5 — Domain Agents | `agents/career-agent` (27 early scaffold stubs archived in `archive/agents/`) | Valid `agent.yaml` + unit tests; zero direct DB imports |
| Tier 6 — Runtime Gateway | `apps/api`, `apps/web` | Composes tiers cleanly with OpenAPI -> TypeScript SDK codegen |

## Related Documents

- [`High-Level-Design.md`](./High-Level-Design.md) — System requirements and NFR targets
- [`Low-Level-Design.md`](./Low-Level-Design.md) — Request flow, ReAct loop, and quarantine pipeline
- [`Event-Architecture.md`](./Event-Architecture.md) — Transactional Outbox and SSE streaming
- [`../ARCHITECTURE.md`](../ARCHITECTURE.md) — Top-level architecture index
- [`../../specs/architecture/C4-Architecture.md`](../../specs/architecture/C4-Architecture.md) — Target enterprise C4 contract
