# Vaeloom Product Context

> Canonical product context for UI/UX, copy, and feature consolidation across
> `SP-00` → `SP-22`.

## What Vaeloom Is

Vaeloom is a **memory-first workspace for education and career**. Users connect
their files, notes, email, and work once; Vaeloom organizes them into searchable
memory, keeps a master resume grounded in evidence, tracks jobs and
applications, and drafts suggested actions that **always require user approval**
before mutating anything external.

## Primary Audience

Students, engineers, and job seekers who want one calm, private workspace
connecting their documents, career history, deadlines, and AI assistance —
without sci-fi jargon, fake telemetry, or bloated dashboards.

## Surface Modes

- **Operate (Default — all `/workspace/*` routes):** Compact, fast, task-first
  UI. Start inside the task with real data visible above `1280×800`. No
  marketing copy or oversized hero headers inside the app.
- **Persuade (`/` landing):** Clear 3-second offer, real product UI previews,
  concise evidence-backed sections, honest CTAs.
- **Read (`/privacy`, `/terms`, `/help`, doc previews):** Calm reading measure
  (`45–75ch`), clear hierarchy, high contrast.

## Voice & Copy Rules

- **Plain, direct English.** Say what a control does (`Save API key`, `Retry`,
  `Archive memory`), never buzzwords (`PIOS DAEMON`, `Zero-Trust Adjudication`,
  `Focus Architecture`, `Cognitive Synthesis`).
- **Never leak internals to users.** No migration counts (`42/42 RLS`), spec IDs
  (`CONT-P12-R06`), env flags (`ENTERPRISE_ROUTES_ENABLED=true`), database names
  (`pgvector`), or cipher internals (`Fernet`, `bcrypt encryption`).
- **Never fake certainty or liveness.** Label `preview`, `synthetic`, and
  unconnected features honestly. Unknown scores/latencies display as
  unavailable, never invented numbers.

## Consolidation Direction

- One home per job: Agents live in **Capabilities**
  (`/capabilities?category=agents`), Memory rollups live in **Memory**
  (`/memory/scale`), Background Jobs live in **Schedule**,
  Appearance/2FA/Sessions/Privacy live in **Settings** (not duplicated inside
  Profile).
- Experimental/admin tools (`Council`, `Vault DID/CRDT`, Enterprise portal) stay
  out of the default individual workflow.
