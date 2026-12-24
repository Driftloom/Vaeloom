# Event Architecture

> **Purpose:** Document Vaeloom's implemented transactional outbox, asynchronous
> audit recording, and Server-Sent Events (SSE) streaming architecture.
> **Status:** ✅ Active (Verified against codebase) **Owner:** Architecture Team
> **Last Updated:** 2026-12-10 **Related ADRs:**
> [`ADR-045`](../adr/ADR-045-transactional-outbox.md),
> [`ADR-028`](../adr/ADR-028-event-driven-architecture-bullmq.md)

## Overview

State-changing domain writes in `apps/api` use the **Transactional Outbox
pattern** (`ADR-045`) implemented in `apps/api/src/api/services/outbox.py` and
persisted in the `outbox_events` table alongside domain rows inside a single
SQLAlchemy transaction. Interactive AI responses stream incrementally over HTTP
Server-Sent Events (`POST /api/v1/agents/chat/stream`), while long-running
background jobs and scheduled triggers are executed by
`api.workers.queue_worker`.

## Outbox Lifecycle & Webhook Delivery Flow

```mermaid
sequenceDiagram
  participant Client as Client / Webhook Caller
  participant API as apps/api (Router + Service)
  participant DB as PostgreSQL / SQLite (Same Txn)
  participant Relay as Outbox Relay / queue_worker
  participant Consumer as Notification / Search / Webhook Sink

  Client->>API: Domain mutation or verified webhook (HMAC-SHA256)
  API->>API: Validate CSRF / Auth / Raw-body HMAC signature
  API->>DB: INSERT/UPDATE domain row + INSERT outbox_events (status='pending')
  DB-->>API: Single atomic COMMIT
  API-->>Client: HTTP 200 / 201 / 202

  Relay->>DB: Claim due pending rows -> status='claimed'
  Relay->>Consumer: Dispatch idempotently (keyed on outbox_events.id)
  alt Delivery Succeeded
    Relay->>DB: UPDATE status='published'
  else Delivery Error (Retries Exhausted)
    Relay->>DB: Record error summary (capped 2000 chars) + status='failed'
  end
```

## Outbox Row State Machine

Defined in `apps/api/src/api/services/outbox.py`:

| State | Meaning | Transition Driver |
| :--- | :--- | :--- |
| `pending` | Recorded atomically with domain mutation | `record_outbox_event(db, ...)` before `db.commit()` |
| `claimed` | Leased by an active relay worker | `publish_due_events(db, ...)` atomic claim |
| `published` | Delivered to sink or dry-run relay complete | Successful publisher callback or `publisher=None` relay |
| `failed` | Bounded error captured (`_MAX_ERROR_CHARS = 2000`) | Unhandled publisher exception; inspectable for replay |

## Streaming & Audit Subsystems

```mermaid
flowchart LR
  CHAT["POST /api/v1/agents/chat/stream"] --> LOOP["run_agent_loop_stream()"]
  LOOP -->|"chunk / tool_call / approval_required / done"| SSE["SSE Text/Event-Stream -> apps/web"]

  REQ["HTTP Requests"] --> AUDIT["AuditMiddleware"]
  AUDIT --> LOGS["agent_actions / document_actions tables"]
```

- **At-least-once consumer guarantee**: Because crashes between sink publish and
  marking `published` can redeliver an outbox item, consumers deduplicate on
  `outbox_events.id`.
- **Deferred enterprise streaming**: Dedicated multi-region Kafka/Debezium CDC
  pipelines and RFC 6962 Merkle hash-chained log sinks are intentionally
  deferred with explicit adoption triggers in
  [`../../TODOS.md`](../../TODOS.md).

## Related Documents

- [`Event-Flow.md`](./Event-Flow.md) — Scenario-level event sequences
- [`C4-Architecture.md`](./C4-Architecture.md) — System containers and components
- [`Low-Level-Design.md`](./Low-Level-Design.md) — Request and agent execution paths
- [`../../specs/architecture/Event-Architecture.md`](../../specs/architecture/Event-Architecture.md) — Enterprise event specification
