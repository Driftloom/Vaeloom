# Event Flow

> **Purpose:** Document how events flow through Vaeloom's transactional
> outbox, asynchronous workers, and SSE streams **Status:** ✅ Active **Owner:**
> Architecture Team **Version:** 1.1 **Last Updated:** 2026-12-10
> **Dependencies:** [`Event-Architecture.md`](./Event-Architecture.md),
> [`Queue.md`](./Queue.md), [`Data-Flow.md`](./Data-Flow.md),
> [`../../specs/architecture/Event-Catalog.md`](../../specs/architecture/Event-Catalog.md),
> [`../backend/Workers.md`](../backend/Workers.md) **Implementation Status:** ✅
> Outbox Ledger (`services/outbox.py`) + Queue Worker

## Overview

Vaeloom records domain side-effect events transactionally alongside database
writes using `outbox_events` (`ADR-045`, `apps/api/src/api/services/outbox.py`).
When a user uploads a document, `apps/api/src/api/ingestion/pipeline.py` parses
the document, screens chunks for prompt-injection quarantine, generates real
embeddings when configured (leaving `emb=None` otherwise), and writes chunks,
embeddings, and memories in the workspace scope. Interactive agent execution
streams over Server-Sent Events (`POST /api/v1/agents/chat/stream`), while
scheduled and background work is dispatched by `api.workers.queue_worker`.

This complements [`Event-Architecture.md`](./Event-Architecture.md) (outbox
state machine and streaming contracts) and
[`../../specs/architecture/Event-Catalog.md`](../../specs/architecture/Event-Catalog.md)
(event catalog). This doc focuses on end-to-end event movement.

## Goals

- Trace event flows for the three most critical scenarios (document ingestion,
 agent execution, memory update)
- Define the event bus topology and routing rules
- Specify dead-letter queue handling and event replay
- Document event versioning and schema evolution in practice
- Establish monitoring for event flow health

## Scope

### In Scope

- Transactional Outbox ledger (`outbox_events` in PostgreSQL / SQLite) + optional worker relay
- Event flow for document ingestion, agent execution, and memory updates
- Failed outbox state tracking (`status='failed'`) and idempotent replay (`outbox_events.id`)
- SSE streaming for interactive agent turns

### Out of Scope

- Event catalog (see
 [`../../specs/architecture/Event-Catalog.md`](../../specs/architecture/Event-Catalog.md))
- Event schema design (see [`Event-Architecture.md`](./Event-Architecture.md))

## Architecture

```mermaid
graph TD
 classDef producer fill:#e3f2fd,stroke:#1565c0,color:#000,stroke-width:2px
 classDef bus fill:#e8f5e9,stroke:#2e7d32,color:#000,stroke-width:1.5px
 classDef consumer fill:#fff3e0,stroke:#e65100,color:#000,stroke-width:1.5px
 classDef dlq fill:#ffcccc,stroke:#cc0000,color:#000,stroke-width:1px

 subgraph Producers["Producers (Single DB Transaction)"]
 API["apps/api Routers & Services<br/>(domain writes + record_outbox_event)"]:::producer
 AI["Orchestrator & Agents<br/>(runs, approvals, memory writes)"]:::producer
 WORKER["api.workers.queue_worker<br/>(schedules, background jobs)"]:::producer
 end

 subgraph Bus["Transactional Outbox Ledger (ADR-045)"]
 STREAM["Table: outbox_events<br/>pending -> claimed -> published / failed"]:::bus
 end

 subgraph Consumers["Downstream Handlers & Consumers"]
 INGEST["Ingestion Pipeline<br/>(parse, quarantine check, embed)"]:::consumer
 MEMORY["Memory & KG Service<br/>(relational KG nodes + pgvector)"]:::consumer
 NOTIF["Notification Dispatcher<br/>(in-app & alerts)"]:::consumer
 SEARCH["Hybrid RRF Search<br/>(vector cosine + lexical)"]:::consumer
 AUDIT["Audit Logger<br/>(agent_actions / document_actions)"]:::consumer
 end

 subgraph DLQ["Failure Inspection"]
 DLQ_STREAM["outbox_events WHERE status='failed'<br/>last_error bounded to 2000 chars"]:::dlq
 end

 Producers-->|"record_outbox_event"| STREAM
 STREAM-->|"publish_due_events"| Consumers
 Consumers-->|"unhandled error"| DLQ_STREAM
```

> **Diagram:** Transactional Outbox flow. Domain writes and outbox entries commit
> in one database transaction; the relay claims `pending` rows and dispatches
> idempotently, recording bounded error summaries on failure.

## Event Flow: Document Ingestion

```mermaid
sequenceDiagram
 participant U as User
 participant API as API Service
 participant STREAM as Event Bus
 participant INGEST as Ingestion Pipeline
 participant EXTRACT as Entity Extractor
 participant EMBED as Embedding Service
 participant MEMORY as Memory Service
 participant SEARCH as Search Indexer
 participant NOTIF as Notification Worker

 U->>API: POST /v1/documents (upload file)
 API->>STREAM: emit document.uploaded { id, type, size, user_id }
 API-->>U: 202 Accepted (processing started)

 STREAM->>INGEST: consume document.uploaded
 INGEST->>INGEST: Download file, detect MIME type
 INGEST->>STREAM: emit document.parsed { id, content, pages, metadata }

 STREAM->>EXTRACT: consume document.parsed
 EXTRACT->>EXTRACT: Extract entities (names, dates, skills, orgs)
 EXTRACT->>STREAM: emit document.entities_extracted { id, entities[] }

 STREAM->>EMBED: consume document.entities_extracted
 EMBED->>EMBED: Generate embeddings (chunk + embed)
 EMBED->>STREAM: emit document.embedded { id, chunks[], vectors[] }

 STREAM->>MEMORY: consume document.embedded
 MEMORY->>MEMORY: Upsert relational Knowledge Graph (nodes/edges) + vector store (pgvector)
 STREAM->>AUDIT: record indexed state

 STREAM->>SEARCH: consume document.indexed
 SEARCH->>SEARCH: Upsert search index

 STREAM->>NOTIF: consume document.indexed
 NOTIF->>NOTIF: Send "Document processed" notification
 NOTIF-->>U: In-app notification
```

## Event Flow: Agent Execution

```mermaid
sequenceDiagram
 participant U as User
 participant API as API Service
 participant STREAM as Event Bus
 participant ORCH as Orchestrator
 participant AGENT as Specialist Agent
 participant MEMORY as Memory Service
 participant GUARD as Guardrails
 participant NOTIF as Notification Worker

 U->>API: POST /v1/agents/run { mission: "optimize resume" }
 API->>STREAM: emit agent.run.requested { id, mission, user_id }
 API-->>U: 202 Accepted

 STREAM->>ORCH: consume agent.run.requested
 ORCH->>ORCH: Classify intent--> select Resume Agent
 ORCH->>STREAM: emit agent.run.dispatched { id, agent: "resume", plan }

 STREAM->>AGENT: consume agent.run.dispatched
 AGENT->>MEMORY: Read user's career memories, skills, achievements
 AGENT->>AGENT: Generate resume optimization (via AI Gateway--> LLM)
 AGENT->>GUARD: Submit output for QA check
 GUARD->>GUARD: Validate: no hallucination, no PII leak, format correct
 GUARD-->>AGENT: approved / rejected

 alt Approved
 AGENT->>MEMORY: Write updated memories (new achievements detected)
 AGENT->>STREAM: emit agent.run.completed { id, result, tokens_used, duration }
 else Rejected
 AGENT->>STREAM: emit agent.run.failed { id, reason: "guardrail_blocked" }
 end

 STREAM->>NOTIF: consume agent.run.completed
 NOTIF-->>U: "Resume optimization complete"
```

## Event Flow: Memory Update Chain

```mermaid
graph TD
 classDef event fill:#e3f2fd,stroke:#1565c0,color:#000,stroke-width:2px
 classDef action fill:#e8f5e9,stroke:#2e7d32,color:#000,stroke-width:1.5px

 E1["memory.created<br/>(source: document, agent, user)"]:::event-->|"upsert graph node"| A1["Relational Knowledge Graph<br/>(nodes & edges in PostgreSQL)"]:::action
 E1-->|"upsert vector"| A2["Vector Store<br/>(pgvector)"]:::action

 A2-->|"vector stored"| E2["memory.vector_stored"]:::event-->|"rerank"| A3["RAG Index<br/>(refresh ranking)"]:::action

 A1-->|"graph updated"| E3["memory.graph_updated"]:::event-->|"sync"| A4["Search Index<br/>(full-text upsert)"]:::action

 E2 & E3-->|"both stored"| E4["memory.indexed"]:::event-->|"notify"| A5["Notification<br/>(memory update confirmation)"]:::action
```

> **Diagram:** The memory update chain. A `memory.created` event triggers
> parallel graph and vector upserts. Each completion triggers downstream
> indexing and notification events.

## Dead-Letter Queue Handling

```text
When an event consumer fails to process an event:
  1. Consumer catches the error and logs structured failure details.
  2. Event is moved to the DLQ stream (vaeloom.dlq) with original payload + error context.
  3. DLQ consumer emits a P3 alert with event type, error message, and affected entity.
  4. Ops reviews DLQ via admin dashboard or CLI.
  5. Ops can:
     a. Retry: re-emit the event to the main stream (after fixing root cause).
     b. Drop: acknowledge and discard (with justification logged).
     c. Edit: modify the payload and re-emit (for schema migration issues).
```

## Event Replay

Events are replayed in two scenarios:

| Scenario | Mechanism | Scope |
| ------------------------- | ------------------------------------------------------ | ---------------------------------- |
| **Recovery from failure** | Replay DLQ events after root cause fix | Single event or batch |
| **Feature backfill** | Replay all events of a type to populate a new consumer | All events of a type, time-bounded |
| **Debugging** | Replay specific events to a staging consumer | Single event, non-production |

```bash
# Replay a failed event from DLQ
vaeloom events replay --source dlq --event-id evt_abc123 --target main

# Backfill: replay all document.uploaded events from the last 7 days to re-index
vaeloom events replay --type document.uploaded --from 2026-07-09 --to 2026-07-16 --target main
```

## Event Schema Versioning

Events follow CloudEvents format with a `specversion` and `type` field. Schema
evolution rules:

| Change type | Example | Action |
| ------------------ | ------------------------------- | ------------------------------------------------------ |
| Add optional field | Add `metadata.source_app` | No version bump; consumers ignore unknown fields |
| Add required field | Add `tenant_id` (required) | Bump to v2; consumer must handle both v1 and v2 |
| Rename field | `file_name` → `filename` | Add new field; deprecate old; support both for 90 days |
| Remove field | Remove `legacy_id` | Bump to v2; v1 consumers must be migrated first |
| Change type | `size: string` → `size: number` | Bump to v2; converter in consumer for backward compat |

## Security

| Concern | Mitigation | Verification |
| ----------------------------------------- | ---------------------------------------------------------------------------------- | --------------------------------------------- |
| Event injection (malicious event emitted) | Events are emitted by authenticated services only; producers sign events with HMAC | Consumer verifies signature before processing |
| Event tampering in transit | TLS between all services; Redis Streams support TLS | Network policy enforcement |
| Sensitive data in event payload | PII fields encrypted at event level; event schema marks sensitive fields | Schema validator rejects unencrypted PII |

## Monitoring

| Metric | Alert Threshold | Severity | Dashboard |
| ----------------------------- | ---------------- | -------- | --------- |
| `event_consumer_lag_seconds` | >30s | P2 | Event Bus |
| `event_dlq_size` | >100 | P2 | Event Bus |
| `event_processing_error_rate` | >1% | P2 | Event Bus |
| `event_throughput_per_second` | Sudden drop >50% | P3 | Event Bus |

## Best Practices

| # | Practice | Rationale |
| --- | ---------------------------------------- | --------------------------------------------------------------- |
| 1 | Every event must be idempotent | Consumers may receive duplicate events (at-least-once delivery) |
| 2 | Never include raw PII in event payloads | Encrypt sensitive fields; include only identifiers |
| 3 | Always set a TTL on events in the stream | Prevents unbounded stream growth (default: 7 days) |
| 4 | Monitor consumer lag continuously | Lag indicates a processing bottleneck that will cause delays |

## Future Improvements

| Improvement | Priority | Complexity | Timeline |
| ------------------------------------------------ | -------- | ---------- | -------- |
| Event schema registry (Avro/Protobuf) | Medium | High | Q2 2027 |
| Exactly-once delivery semantics | Low | High | Q3 2027 |
| Self-healing DLQ (auto-retry transient failures) | High | Medium | Q1 2027 |

## Related Documents

- [`Event-Architecture.md`](./Event-Architecture.md) — transactional outbox and streaming design
- [`Data-Flow.md`](./Data-Flow.md) — data flow through the system
- [`../../specs/architecture/Event-Catalog.md`](../../specs/architecture/Event-Catalog.md) — event
 catalog
- [`../backend/Workers.md`](../backend/Workers.md) — worker processes
- [`./Queue.md`](./Queue.md) — queue architecture
