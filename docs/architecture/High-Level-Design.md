# High-Level Design

> **Purpose:** High-level architectural design for Vaeloom **Status:** ✅
> Upgraded to enterprise quality **Canonical source:**
> [`vaeloom-complete-documentation.md`](../../archive/monoliths/vaeloom-complete-documentation.md#4-system-architecture)

## System Context

```mermaid
graph TD
 User[User]--> Web[Web App Next.js]
 User-.-> Desktop[Desktop Companion (Phase 2 Roadmap)]
 User-.-> VSCode[VS Code Extension (Phase 2 Roadmap)]
 Web--> API[Backend Service FastAPI]
 API--> PG[(PostgreSQL)]
 API--> Redis[(Redis Cache/Queue)]
 API--> Claude[Claude API]
```

## Service Responsibilities

| Service  | Tech                 | Responsibility                                              |
| -------- | -------------------- | ----------------------------------------------------------- |
| apps/web | Next.js, React       | Frontend, SSR, UI                                           |
| apps/api | FastAPI, Python 3.12 | Auth, CRUD, permissions, agents, memory, RAG, model routing |

## Key Design Decisions

| Decision                       | Rationale                                                            |
| ------------------------------ | -------------------------------------------------------------------- |
| Monolithic FastAPI backend     | Single deployable, simpler ops; all AI and CRUD logic in one service |
| PostgreSQL + extensions at MVP | One database to operate; migrate to dedicated when needed            |
| MCP-shaped tools from day one  | Transport change, not rewrite, when real MCP arrives                 |
| Event bus for agent actions    | Decouple "something happened" from "who needs to know"               |

## Common Mistakes

| Mistake                                                 | Why It's a Problem                                                                                                                                              |
| ------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Frontend accessing the AI service or database directly  | Every direct access path bypasses the permission engine and audit log — the API layer must be the sole gateway for all data access                              |
| Over-engineering scalability before proving the product | Building a Kubernetes cluster with auto-scaling for an MVP with 10 users adds months of complexity — start simple (PaaS, one database) and scale when validated |
| Ignoring the event bus for agent-to-agent communication | Agents calling each other directly (even via HTTP) creates tightly coupled, hard-to-debug chains — event-based communication decouples producers from consumers |
| Treating the two-service backend split as optional      | A monolithic API+AI service makes it impossible to scale them independently or use Python's AI ecosystem properly — the split is non-negotiable                 |

## Best Practices

| Practice                                                                              | Rationale                                                                                                                                                                                     |
| ------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Enforce that all frontend traffic routes through the backend service                  | The frontend talks to the backend (FastAPI); all logic runs within the single backend service                                                                                                 |
| Start with the simplest viable infrastructure and upgrade only when metrics demand it | PaaS + managed PostgreSQL + Redis handles thousands of users — migrate to Kubernetes only when auto-scaling, multi-region, or complex traffic management requires it                          |
| Decouple agent actions through the event bus, not direct calls                        | When an agent publishes `memory.updated` instead of calling `MemoryAgent.update()`, any future consumer can subscribe without changing the producer                                           |
| Adopt the two-service backend split from day one even if both run on the same box     | Deploying them as separate processes (even on the same instance) enforces the API boundary and makes the eventual split to separate instances a deployment change, not an architecture change |

## Security

| Concern                                                         | Mitigation                                                                                                                                                                              |
| --------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Inter-service API exposure to the public internet               | The AI service's internal RPC endpoints must not be publicly accessible — configure network policies (VPC, security groups) so the AI service only accepts traffic from the API service |
| Authentication bypass through internal service-to-service calls | Internal RPC calls between services must carry authentication (service tokens or mTLS) — an attacker who reaches an internal endpoint should still be authenticated                     |
| API gateway as a single point of trust                          | The API gateway is the only entry point for external traffic — ensure it enforces all auth, rate limiting, and input validation before forwarding to internal services                  |

## Performance

| Concern                                | Guideline                                                                                                                                                                                    |
| -------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Inter-service latency overhead         | Each internal RPC call between API and AI service adds 5-50ms of network latency — batch related requests (e.g., fetch all dashboard data in one call) rather than making 5 sequential calls |
| SSR rendering cost for real-time pages | Server-side rendering every Chat or Memory Graph page adds unnecessary server load — use SSR for content pages (Dashboard, Settings) and CSR for interactive pages (Chat, Workspace)         |
| CDN caching for static assets          | Versioned static assets (JS, CSS, images) should be served through CDN with long cache headers (1 year) — eliminates repeat requests for unchanged assets after the first load               |

## Goals

- Document the modular monolith boundary between frontend (`apps/web`) and backend (`apps/api`)
- Establish communication patterns between components to ensure clean boundaries
- Set security guidelines that prevent unauthorized tenant or route access
- Define performance expectations for each architectural layer
- Document architectural invariants that must not be violated during development

## Scope

| In Scope                                             | Out of Scope                                                          |
| ---------------------------------------------------- | --------------------------------------------------------------------- |
| Two-tier architecture (`apps/web` + `apps/api`)      | Detailed class-level design and implementation                        |
| Client-to-API communication and internal module boundaries | Multi-region Kubernetes/Kafka topology (`TODOS.md`)             |
| High-level security boundaries (CSRF, JWT, FORCE RLS) | Specific encryption algorithm configuration                          |
| Performance guidelines per layer                     | Exact auto-scaling thresholds and instance sizing                     |
| Architectural decision records and rationale         | CI/CD pipeline and deployment workflow specifics                      |
| Web Application UI & REST/SSE API                    | Desktop Companion & VS Code Extension (Deferred / Post-MVP)           |

## Functional Requirements

| ID        | Requirement                                                               | Priority |
| --------- | ------------------------------------------------------------------------- | -------- |
| HLD-FR-01 | System must provide a web-based user interface for all features           | P0       |
| HLD-FR-02 | All user requests must be authenticated before reaching internal services | P0       |
| HLD-FR-03 | System must support document upload, processing, and memory storage       | P0       |
| HLD-FR-04 | Agent outputs must be validated before being presented to users           | P1       |
| HLD-FR-05 | System must provide real-time notifications for async operations          | P1       |

## Non-Functional Requirements

| ID         | Requirement                                  | Target    | Measurement                      |
| ---------- | -------------------------------------------- | --------- | -------------------------------- |
| HLD-NFR-01 | Page load time for content pages             | < 2s      | Lighthouse performance audit     |
| HLD-NFR-02 | AI service response for agent interactions   | < 10s     | End-to-end agent response timing |
| HLD-NFR-03 | Concurrent user capacity without degradation | 500 users | Load testing suite               |
| HLD-NFR-04 | Maximum authentication processing time       | < 200ms   | Auth middleware timing metrics   |

## Components

| Component       | Responsibility                                                      | Technology                 | Scale Strategy                                    |
| --------------- | ------------------------------------------------------------------- | -------------------------- | ------------------------------------------------- |
| Web Frontend    | SSR rendering, client routing, static asset serving                 | Next.js, React, TypeScript | CDN caching + horizontal auto-scaling             |
| Backend Service | Authentication, rate limiting, request routing, agents, memory, RAG | FastAPI, Python 3.12       | Stateless horizontal scaling behind load balancer |
| PostgreSQL      | Relational data, graph entities, vector embeddings                  | PostgreSQL 16 + pgvector   | Vertical → read replicas → partitioning           |

## Data Flow

1. User initiates a request from the browser (`apps/web`, Next.js 15 App Router)
2. `apps/web` forwards REST or SSE requests with Bearer JWT, `X-CSRF-Token`, and `X-Workspace-ID` to `apps/api` (FastAPI modular monolith)
3. `TenantMiddleware` verifies workspace membership and binds `app.tenant_id`, `app.workspace_id`, and `app.user_id` session GUCs
4. For agentic operations, the Orchestrator (`router.py` / `supervisor.py` / `loop.py`) retrieves grounded context from PostgreSQL (`pgvector` + relational KG) or local `demo.db`, runs the Plan-Act-Observe loop, and validates outputs via `_qa_gate_output()`
5. Responses stream via SSE (`POST /api/v1/agents/chat/stream`) or return JSON with `--no-server-header`, while domain mutations record transactional rows in `outbox_events` (`services/outbox.py`)

## Scalability

| Dimension                        | Current Limit | 10x Strategy                                 | 100x Strategy                               |
| -------------------------------- | ------------- | -------------------------------------------- | ------------------------------------------- |
| Frontend concurrent sessions     | 500           | CDN caching + auto-scaling web instances     | Multi-region edge deployment                |
| API request throughput           | 100 req/s     | Horizontal auto-scaling + connection pooling | Global load balancing with traffic shaping  |
| AI service concurrent agent runs | 20            | Queue-driven worker pool expansion           | Dedicated GPU-backed agent workers          |
| Data storage volume              | 100GB         | Vertical database scaling + archival         | Read replicas + partitioning + cold storage |

## Error Handling

| Error Scenario                               | Detection                           | Mitigation                                                   | Recovery                                     |
| -------------------------------------------- | ----------------------------------- | ------------------------------------------------------------ | -------------------------------------------- |
| Frontend fails to reach `apps/api`           | Network error in browser            | SWR retry and visible degraded state banner                  | Retry on connectivity restoration            |
| Auth token expired or CSRF mismatch          | 401 / 403 response from middleware  | Refresh token rotation or CSRF token refresh (`GET /csrf-token`) | Re-authenticate cleanly via `/login`     |
| Orchestrator QA gate blocks unsafe output    | `_CRITICAL_MARKERS` match in gate   | Fail closed (`HTTP 500`, zero raw marker disclosure)         | Log correlation ID for incident inspection   |
| External model API unavailable               | Provider timeout / HTTP error       | `LoopSafetyTracker` budget enforcement and honest fallback message | Retry or switch configured model provider |

## Monitoring

| Metric                     | Alert Threshold          | Severity | Dashboard                  |
| -------------------------- | ------------------------ | -------- | -------------------------- |
| Frontend SSR response time | > 2s p95 for 5 minutes   | Warning  | Frontend Performance       |
| API Gateway p99 latency    | > 1s for 5 minutes       | Critical | API Gateway Performance    |
| AI service error rate      | > 5% of agent runs       | Critical | AI Service Health          |
| Auth provider availability | < 99.9% uptime in 1 hour | Critical | External Dependency Status |

## Configuration

| Variable              | Purpose                                        | Default | Required |
| --------------------- | ---------------------------------------------- | ------- | -------- |
| `NEXT_PUBLIC_API_URL` | Public-facing FastAPI (`apps/api`) endpoint    | `http://localhost:8000` | Yes |
| `DATABASE__URL`       | PostgreSQL 16 + pgvector or local SQLite demo DB | `sqlite+aiosqlite:///./demo.db` | Yes |
| `JWT_SECRET`          | Signing secret for access/refresh JWTs         | —       | Yes      |
| `ENCRYPTION_KEY`      | Fernet key for encrypted connector secrets     | —       | Yes      |
| `ENTERPRISE_ROUTES_ENABLED` | Enable enterprise portal routes (`/admin`, `/billing`) | `false` | No |

## Risks

| Risk                                                        | Likelihood | Impact   | Mitigation                                                         |
| ----------------------------------------------------------- | ---------- | -------- | ------------------------------------------------------------------ |
| Cross-tenant data access bypassing application filters      | Low        | Critical | Fail-closed PostgreSQL FORCE RLS (`0077`/`0078`) on tenant tables  |
| Monolith growth increasing domain coupling                  | Medium     | Medium   | Strict tier boundaries checked in CI by `scripts/verify_architecture.py` |
| Auth provider or token refresh failure                      | Medium     | High     | Refresh rotation, cookie-backed CSRF, structured error handling    |
| Blocking synchronous work inside request threads            | Low        | Medium   | Transactional outbox (`outbox_events`) + `api.workers.queue_worker` |

## Limitations

| Limitation                                            | Impact                                | Workaround                                   | Future Resolution                             |
| ----------------------------------------------------- | ------------------------------------- | -------------------------------------------- | --------------------------------------------- |
| Single modular monolith deployment unit               | API and orchestrator scale together   | Scale `apps/api` and `queue_worker` horizontally | Extract bottleneck domains only when needed |
| SQLite `demo.db` intended for single-user local demos | Not safe for concurrent public hosts  | Require PostgreSQL 16 + pgvector + RLS in prod | Managed PostgreSQL + read replicas (`TODOS.md`) |
| No offline PWA client mutation queue                  | Requires network access to `apps/api` | Export compiled resume PDF / Markdown artifacts | Add OPFS offline queue only if demanded       |

## Examples

### Architecture Boundary Verification

```bash
python scripts/verify_architecture.py
```

### Generate OpenAPI & TypeScript SDK Types

```bash
pnpm gen:openapi && pnpm check:sdk-types
```

### Start Local Modular Monolith Stack

```bash
pnpm demo
```

## Future Improvements

| Improvement                                          | Priority | Trigger Reference | Status |
| ---------------------------------------------------- | -------- | ----------------- | ------ |
| Multi-region Kubernetes + Istio service mesh         | Deferred | [`../../TODOS.md`](../../TODOS.md) | Tracked |
| Dedicated Kafka / Debezium event streaming           | Deferred | [`../../TODOS.md`](../../TODOS.md) | Tracked |
| Read-replica query routing + PgBouncer pooling       | Deferred | [`../../TODOS.md`](../../TODOS.md) | Tracked |

## Related Documents

- [`System-Design.md`](./System-Design.md)
- [`Low-Level-Design.md`](./Low-Level-Design.md)
- [`C4-Architecture.md`](./C4-Architecture.md)
- [`../../archive/monoliths/vaeloom-complete-documentation.md`](../../archive/monoliths/vaeloom-complete-documentation.md#4-system-architecture)
