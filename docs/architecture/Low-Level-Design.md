# Low-Level Design

> **Purpose:** Code-adjacent low-level design of Vaeloom's request pipeline,
> ReAct orchestrator loop, ingestion quarantine path, and database isolation.
> **Status:** ✅ Active (Verified against codebase) **Owner:** Architecture Team
> **Last Updated:** 2026-12-10 **Related ADRs:**
> [`ADR-005`](../adr/ADR-005-agent-orchestrator.md),
> [`ADR-013`](../adr/ADR-013-multi-tenancy.md),
> [`ADR-021`](../adr/ADR-021-approval-idempotency-persistence.md),
> [`ADR-031`](../adr/ADR-031-input-sanitization-retrieved-content.md)

## Overview

This document maps concrete module execution paths inside `apps/api` and
`apps/web`, focusing on the four load-bearing engineering invariants enforced in
code and tests.

## 1. Zero-Trust Request & RLS Execution Flow

Every workspace API request from `apps/web` (`apps/web/src/lib/api-client.ts`)
carries a Bearer JWT, `X-Workspace-ID`, and `X-CSRF-Token` (double-submit cookie
on mutating methods).

```mermaid
sequenceDiagram
  participant Web as apps/web (SWR / Form)
  participant MW as Security & Tenant Middleware
  participant Router as FastAPI Router (47 modules)
  participant Service as Domain Service / Repo
  participant DB as PostgreSQL 16 (FORCE RLS)

  Web->>MW: Request + JWT + X-CSRF-Token + X-Workspace-ID
  MW->>MW: Correlation ID, BodySize, PromptInjection check
  MW->>MW: Verify CSRF double-submit cookie & decode JWT tenant_id
  MW->>MW: Verify workspace membership (404 IDOR mask on mismatch)
  MW->>Router: Inject app.tenant_id, app.workspace_id, app.user_id
  Router->>Service: Validated Pydantic request schema
  Service->>DB: SET LOCAL app.tenant_id / app.workspace_id in txn
  DB-->>Service: Rows matching RLS policy (0 rows if GUCs unset)
  Service-->>Web: Serialized JSON response (--no-server-header)
```

- **Fail-closed tenancy**: Alembic migrations `0077_rls_enforce.py` and
  `0078_rls_assert.py` verify that every tenant-bearing table in `public`
  enforces Row-Level Security without permissive `USING (true)` bypasses.
- **Enterprise route gating**: When `ENTERPRISE_ROUTES_ENABLED=false` (default
  for standard workspaces), Next.js gated routes (`/admin`, `/billing`,
  `/feature-flags`) skip SWR background fetches and render `<EnterpriseGated />`
  instead of firing 404 requests.

## 2. Agent Orchestrator Loop & QA Gate

```mermaid
flowchart TD
  REQ["User Prompt / Goal"] --> SUP["Supervisor / Router (router.py / supervisor.py)"]
  SUP --> SPEC["Resolve Specialist Agent Handler<br/>(apps/api/src/api/agents/*)"]
  SPEC --> TRACK["Init LoopSafetyTracker<br/>max 3 iters · 12 tool calls · 12k tokens · $0.50 · 120s"]
  TRACK --> PLAN["Plan Phase"]
  PLAN --> ACT["Act Phase (LLM + Scoped MCP Tools)"]
  ACT --> GATE{"Safety / Consequential Action?"}
  GATE -->|"High-Risk Tool"| HMAC["Approval Service (approval.py)<br/>SHA-256 payload HMAC verification -> HTTP 403 on mismatch"]
  HMAC -->|"Approved"| OBS["Observe & Record Tool Result"]
  GATE -->|"Read-Only / Low-Risk"| OBS
  OBS --> QA{"_qa_gate_output()"}
  QA -->|"Pass"| MEM["Publish Memory + Embedding + Outbox Event"]
  QA -->|"Fixable Gap & Budget Remaining"| ACT
  QA -->|"Critical Marker (_CRITICAL_MARKERS)"| FAIL["Fail-Closed HTTPException(500) (No Raw Leak)"]
```

- **Cycle & budget protection**: `LoopSafetyTracker` (`apps/api/src/api/orchestrator/loop_safety.py`)
  enforces iteration, token, cost, wall-clock timeout, and tool-oscillation
  caps across both non-streaming (`run_agent_loop`) and streaming
  (`run_agent_loop_stream`) execution paths.
- **Honest clarification over synthetic stubs**: When required user career data
  is missing (e.g., empty profile in `resume_agent` or missing metrics in
  `analytics_agent`), handlers delegate cleanly to `fallback()` / clarifying
  prompts instead of fabricating fake bullet points or KPIs.

## 3. Document Ingestion & Quarantine Isolation

```mermaid
flowchart LR
  UPLOAD["Upload / Raw Text"] --> PARSE["Parse Document<br/>(PyMuPDF / python-docx / plain text)"]
  PARSE --> SPLIT["Chunk into DocumentChunk rows"]
  SPLIT --> SCAN{"Prompt Injection /<br/>Unsafe Content Check"}
  SCAN -->|"Clean Chunk"| EMBED["Generate Real Embedding<br/>(Gemini / Configured Provider)"]
  EMBED -->|"Success"| ACTCHUNK["DocumentChunk (status=active) +<br/>Embedding + Memory (with vector_id)"]
  EMBED -->|"Provider Unconfigured / Error"| NOZERO["DocumentChunk (embedding_id=None)<br/>(No zero-vector fabrication)"]
  SCAN -->|"Suspicious Chunk"| QUAR["Quarantined Chunk<br/>metadata.quarantined=true, emb=None<br/>Skip Embedding & Skip active Memory"]
```

- **Zero-vector prevention**: Unconfigured or failed embedding calls leave
  `emb=None` rather than writing `[0.0] * 1536`, preventing artificial cosine
  clustering in vector search.
- **Quarantine isolation**: Suspect chunks remain inspectable as
  `metadata.quarantined=True` audit artifacts with `embedding_id=None`, excluded
  from active vector retrieval and memory synthesis (`apps/api/src/api/ingestion/pipeline.py`).

## Related Documents

- [`C4-Architecture.md`](./C4-Architecture.md) — C4 Context, Container, and Component views
- [`Event-Architecture.md`](./Event-Architecture.md) — Transactional Outbox and real-time streaming
- [`High-Level-Design.md`](./High-Level-Design.md) — High-level requirements and boundaries
- [`../../specs/architecture/Low-Level-Design.md`](../../specs/architecture/Low-Level-Design.md) — Low-level design specification
