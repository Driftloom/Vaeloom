# Vaeloom — Showcase Case Study

> What it is, the hard problems it solves, how to see it work, and what it
> honestly does not do yet. Numbers below are measured from this tree —
> see [README](../README.md#verification) for how each was obtained.

## The problem

Students and early-career professionals keep their evidence of work —
resumes, certificates, code, recruiter mail — scattered across tools that
do not talk to each other. Every application then starts from a blank
document, and every AI assistant starts from zero context.

Vaeloom turns those documents into durable, structured memory, then runs
permission-scoped agents over that memory: a living resume, semantic ATS
scoring, tailored applications — with a human approval gate before
anything is sent.

## The hero journey (90 seconds)

1. **Import** — upload documents; they are chunked, embedded, and linked
   into a knowledge graph next to relational records.
2. **Search** — vector similarity fused with keyword matching (RRF),
   scoped by tenant, workspace, and user on every read; graph traversal
   is a separate knowledge-graph endpoint.
3. **Tailor** — an agent drafts a resume variant for a specific job,
   scored against the posting's requirements.
4. **Approve** — a human reviews and approves before submission. An agent
   can prepare an application; it can never send one alone.

Run it locally: `pnpm install && pnpm demo`, then sign in at
`http://localhost:3000/login` with `demo@vaeloom.app / demo1234`.
`pnpm demo --doctor` checks the toolchain first and prints the exact fix
for anything missing. Measured 2026-12-10: `pnpm demo --reset` was
login-ready in 102.8s with dependencies installed (launch → ready banner);
a first clone adds install time. Screenshots and the demo GIF in
[README](../README.md) were recorded from this seeded demo.

## Three hard problems (the part worth reading)

### 1. Row-level security that fails closed

PostgreSQL RLS is only as good as its context. Vaeloom sets
`app.tenant_id`, `app.workspace_id`, and `app.user_id` as
**transaction-scoped** GUCs; a query issued after the session block reads
zero rows and does not raise. Policies put the workspace group inside
parentheses under a top-level `AND`, because SQL binds `AND` tighter than
`OR` and a flat predicate can leave one branch unconstrained while still
looking correct. A migration-time assertion fails the chain if any public
table lacks RLS or a policy. Full invariant list:
[RLS exposure notes](security/RLS-SERVICE-POLICY-EXPOSURE.md).

### 2. The cross-tenant account oracle

An organization member list publishes names and emails. Answering `403`
for a user from another tenant would confirm the account exists. Vaeloom
answers `404 not_found` — the same as an unknown id — and binds
invitations to the issuing tenant. This is an anti-enumeration decision
most systems never notice they got wrong.

### 3. An agent result is not trusted until it is checked

The ReAct loop runs under spend, token, quota, and tool ceilings that
short-circuit immediately, and its QA gate (schema, PII, harm, grounding)
blocks rejected output before it reaches the user — regression tests prove
that path. The supervisor/graph path is deliberately different: after
three failed QA attempts it returns the output flagged
`qa_flag="best_effort_after_retries"` with pending approvals attached,
rather than discarding the user's request. That supervisor helper supplies no
grounding context, so the grounding judge skips grounding validation on that
path; grounding is therefore not guaranteed for every result, and rejected
supervisor output can still reach the user with its flag. Scope gates deny
unauthorized tools on every path.

## Measured state of this tree

| Signal | Result |
| --- | --- |
| Backend tests | 5,658 passed / 90 skipped / 2 xfailed in the last full serial run (1 flaky failure since fixed); scoped suites run in minutes |
| Frontend tests | 1,354 tests across 95 suites |
| API contract | 352 paths / 439 operations (committed OpenAPI) |
| Migrations | 80, head `0080`; rollback-refusal proof via `pnpm verify:pg` |
| Architecture records | 49 ADRs |

## Known limits (stated, not hidden)

- **Pre-fix memory rows are not vector-searchable yet.** New writes embed
  centrally in `build_memory` (best-effort, EEO carve-out) and publish to
  the vector index when the caller supplies an id; rows written before
  that change carry no vector until a backfill runs, and are found by
  keyword/filter search meanwhile. Profile updates clear the stored
  vector when content changes rather than ranking stale text.
  `/api/v1/...` path counts describe
  the committed OpenAPI contract (enterprise routes enabled); the default
  local process mounts a subset.
- **No public deployment is included in this repository.** The demo runs
  locally on SQLite with a mock LLM; the PostgreSQL path is proven by
  `pnpm verify:pg` and CI. Two separate policies, often conflated: cloud
  credentials must never live in local `.env` files (storage policy), and
  `ALLOW_REMOTE_DDL` only gates the *migration target* hostname — it
  checks nothing about what the local files contain.
- **Twelve scopeless tables** (8 operational, 2 marketplace public-by-design,
  2 global infra) keep service-role policies by documented, accepted risk —
  each has a named call site in the security doc above. The six
  tenant-bearing tables that shared the pattern were closed by migrations
  0075–0078.
- **SAML 2.0 SSO is wired** (metadata/login/callback endpoints, signature
  verification, replay rejection). Until an IdP is configured, metadata
  still serves SP XML while login/callback answer 503. Accessibility is
  targeted at WCAG 2.1 AA; an AAA claim
  would fail on current muted-text tokens and is not made.

## Where to go next

- [README](../README.md) — demo, architecture, verification commands
- [Completion plan](showcase-completion-plan.md) — what "showcase-complete"
  was scoped to, and what was deliberately deferred (with triggers)
- [AGENTS.md](../AGENTS.md) — the invariants a contributor must not break
