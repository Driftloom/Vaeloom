<!-- /autoplan restore point: original user plan pasted in chat 2026-12-09 (52 modules, ~1,200 items, Phases 0-23); branch master @ cbb359d2 -->
# Vaeloom — Showcase Completion Plan (/autoplan review)

> Goal as stated by owner: "make this project complete, put in showcase of my
> profile, complete the things required for it." The pasted master plan covers
> 52 modules / ~1,200 enterprise items / 24 phases. This file is the autoplan
> review of that plan: CEO → Design → DX → Eng, auto-decided with the 6 gstack
> principles, taste/user challenges surfaced only at the final gate.

## Phase 0 — Intake + evidence audit (measured this session, 2026-12-09)

| Fact | Evidence |
| --- | --- |
| Branch / tree | `master` @ `cbb359d2`, clean |
| Frontend routes | 72 `page.tsx` under `apps/web/src/app` |
| DB migrations | 80 revisions, head `0080` |
| ADRs | 48 ADR files (001–048) + `README.md` index in `docs/adr/`; README's "48" is correct |
| Backend tests | 461 `test_*.py` files; README: 5,750 collected, serial run 2h36m |
| Frontend tests | 77 test files; README: 1,354 tests / 95 suites |
| API surface | README: 352 paths / 439 operations, OpenAPI committed |
| Screenshots | 6 in `docs/screenshots/` (dashboard, memory, KG, applications, resume, agents) |
| CI | 11 workflow files in `.github/workflows/` |
| Live deployment | **None committed** — no `vercel.json`/`render.yaml`/`fly.toml`; README: "this repository does not include a deployment" |
| License contradiction | `LICENSE` = MIT (© 2026 Vaeloom) vs README footer: "Proprietary" |
| Demo path | `pnpm demo` → SQLite + mock LLM, seeded, `demo@vaeloom.app` |
| Codex voice | **Unavailable** (binary not found) → `[subagent-only]` degradation |

UI scope: **yes** (55+ pages in plan §7). DX scope: **yes** (SDKs, OpenAPI,
connectors, onboarding). Both Phase 2 and Phase 2.5 therefore run.

### Known gaps already documented in-repo (not new discoveries)

- Golden retrieval `r15` fixture vs `router.py` drift (`AGENTS.md`).
- 23 of 25 `build_memory(...)` writers store no embedding → profile imports
  are not vector-searchable (README "Known limits").
- Enterprise auth partial: SAML service exists; `AGENTS.md` says not wired to
  the router while README §3 describes live Keycloak replay verification —
  the two docs disagree and must be reconciled before any showcase claim.
- 12 scopeless tables keep `USING (true)` service policies — accepted,
  documented risk (`docs/security/RLS-SERVICE-POLICY-EXPOSURE.md`).
- Demo targets local SQLite; Postgres path proven only via `pnpm verify:pg`.

## Phase 1 — CEO Review (primary reviewer; dual voices pending)

**Mode: SELECTIVE EXPANSION** (autoplan default, P1+P2).

### Premises (0A)

| # | Premise in the pasted plan | Verdict |
| --- | --- | --- |
| P-1 | "Complete" = all 52 modules / ~1,200 items shipped | **Clearly wrong for a showcase.** A profile visitor verifies claims in minutes; 1,200 enterprise items are unverifiable and mostly invisible. → User Challenge UC-1 at gate |
| P-2 | The listed enterprise gaps are missing | **Refuted by the plan's own §6 audit** (CONTRIBUTING, SDKs, Terraform, K8s, k6, seed script, compose files all exist) |
| P-3 | More features → stronger showcase | **Inverted.** Contradictory claims (LICENSE MIT vs README "Proprietary"; 48 vs 49 ADRs; SAML "not wired" vs "verified live") actively damage credibility |
| P-4 | Local `pnpm demo` is enough proof | **Half wrong.** Recruiters/hiring managers will not install Python 3.12 + uv + pnpm. Proof must be reachable in <60s: live URL or recorded media |
| P-5 | Enterprise production readiness is the goal | Wrong audience. Showcase goal is *demonstrated engineering judgment*, not SOC 2 / multi-region DR |

### What already exists (0B — leverage map)

72 routes, landing page with real metadata/OG, 352-path API, RLS + rollback
proof, ReAct + QA gate, approval-gated applications kanban, resume/ATS,
hybrid search, 6 screenshots taken from the seeded demo, `pnpm demo`,
48–49 ADRs, 11 CI workflows, SDKs, Terraform/K8s configs. The showcase does
not need new capability; it needs **verifiability**.

### Alternatives (0C-bis)

| Option | Effort | Risk | Verdict |
| --- | --- | --- | --- |
| A. Full 24-phase enterprise plan | Years / team | Never finishes; showcase rots | Reject (P3 pragmatic) |
| B. Showcase slice: fix contradictions, live link or GIF, badges, case-study doc, scoped green tests, deploy config | Days | Low | **Pick (P1 completeness within showcase scope)** |
| C. Docs polish only, freeze code | Hours | Demo path unverified; claims still unproven | Reject: happy-path only, 7/10 |

### Dream state (0C)

CURRENT: strong code, contradictory claims, no live proof →
THIS PLAN: every README claim checkable in <5 min, one-command demo verified,
 contradictions removed →
12-MONTH IDEAL: the actual enterprise plan, owned by a team, funded by revenue.

### Error & Rescue Registry (CEO §2)

| Failure | Rescue | Owner in plan |
| --- | --- | --- |
| `pnpm demo` fails on visitor machine (Python/uv/Playwright missing) | Preflight check in `scripts/demo.mjs` printing exact fix per missing tool; GIF fallback needs no install | Slice item S-3 |
| License contradiction deters reuse/fork | Decide MIT vs Proprietary once; align `LICENSE` + README footer | Slice item S-1 |
| Recruiter hits login wall on landing | Public read-only demo mode or recorded walkthrough link above the fold | Slice item S-2/S-4 |

### Failure Modes Registry (preliminary; Eng finalizes)

| # | Mode | Severity | Mitigation |
| --- | --- | --- | --- |
| FM-1 | Showcase claims numbers nobody re-measured (test counts, ADR count) | High | Re-measure or delete; AGENTS.md honesty rule already bans fabricated numbers |
| FM-2 | Demo seed drifts from UI (empty states on first login) | High | `pnpm demo` smoke in CI; screenshot refresh from seeded demo only |
| FM-3 | Full-suite test run takes 2h36m serial → nobody verifies | Medium | Scoped fast gate documented; full suite CI-only |

### NOT in scope (Phase 1)

All Phase 0–23 enterprise items requiring new infra, vendors, or team-scale
work: multi-region K8s/Istio/SPIFFE, BYOK KMS, Kafka/Merkle audit, SCIM
server, 10 ATS connectors, background-check vendors, Stripe/Metronome
billing, RLAIF/DSPy, gVisor sandbox, i18n/RTL/PWA, WCAG AAA program.
Deferred to `TODOS.md` candidates at the gate; rationale: invisible to a
showcase visitor and unverifiable from this repo alone (P3).

### CLAUDE SUBAGENT (CEO — strategic independence) `[subagent-only; Codex unavailable]`

12 findings. Critical: (1) 1,200 enterprise items invisible to a <60s profile
visitor — redefine success as evaluator action; (2) audience contradiction —
README targets students/early-career, Phases 0–23 target enterprise IT;
pick hiring managers/founders judging the owner; (3) no done/deadline/budget
— time-box to the showcase window; (4) missed 10x reframe — one live hero
journey (import → hybrid search → agent-tailored application → human approval)
beats 23 phases, and it exposes the 23/25 no-embedding writers gap; (5)
6-month regret: half-wired SAML/SCIM/BYOK + stale screenshots + no deploy;
(7) roof before foundation — Phase 0 must be remediation only (license, SAML
claims, embedding gap, `r15`, public deploy). High: (6) cut counting
(5,750 tests / 352 paths read as sprawl; lead with 3–5 verifiable hard
problems); (8) cost the alternatives (freeze-and-package dominates);
(9) compete on fail-closed RLS + approval-gated agents shown live;
(10) `pnpm demo` toolchain friction filters out exactly the target visitor;
(11) enterprise claims without deployment/customers = false-assurance risk.
Medium: (12) deletion test — no showcase payoff this quarter = cut.

### CEO DUAL VOICES — CONSENSUS TABLE

```
CEO DUAL VOICES — CONSENSUS TABLE:
═══════════════════════════════════════════════════════════════
  Dimension                           Primary  Subagent  Consensus
  ──────────────────────────────────── ─────── ─────── ─────────
  1. Premises valid?                   NO       NO      AGREE (Codex N/A)
  2. Right problem to solve?           NO       NO      AGREE (Codex N/A)
  3. Scope calibration correct?        NO       NO      AGREE (Codex N/A)
  4. Alternatives sufficiently explored? NO     NO      AGREE (Codex N/A)
  5. Competitive/market risks covered? PARTIAL  NO      DISAGREE→gate
  6. 6-month trajectory sound?         NO       NO      AGREE (Codex N/A)
═══════════════════════════════════════════════════════════════
```

Both reviewers agree the user's stated scope should change → **User
Challenge UC-1** (never auto-decided; surfaced at gate). New slice items
from this voice: S-5 hero-journey demo recording; S-6 embedding-gap fix is
product code — deferred unless hero journey needs it (Eng decides); S-7
deletion test applied to every module in §6 corrections.

> **Phase 1 complete.** Codex: unavailable. Claude subagent: 12 issues
> (7 critical). Consensus: 5/6 dimensions agree primary↔subagent, 1
> disagreement → surfaced at gate. Passing to Phase 2.

## Phase 2 — Design Review (primary reviewer; dual voice pending)

Design scope completeness: **5/10** — real `DESIGN.md` token system and a
built landing page exist, but the plan specifies almost no concrete screens;
it lists technologies (OPFS, WebGL graphs, generative UI) instead of states.

| Dimension | Score | Finding |
| --- | --- | --- |
| Information hierarchy | 6/10 | Landing page is information-rich (hero, sections, FAQ, CTA) but a showcase visitor's first question — "can I see it work?" — has no above-the-fold answer: no live link, no GIF, screenshots live only in README |
| Missing states | 5/10 | Plan never specifies loading/empty/error states for new surfaces; existing app has `loading.tsx`/`error.tsx` patterns to reuse (P4 DRY) |
| User journey | 5/10 | Behavioral-psychology onboarding (20% endowed progress, 80% milestone) is asserted, not evidenced; no funnel instrumentation exists to prove it |
| Responsive | 6/10 | Tailwind breakpoints exist; plan's PWA/offline scope is disproportionate for showcase |
| Accessibility | 6/10 | Recent commit fixed `/schedule` contrast (WCAG 1.4.3); plan targets AAA 7:1 globally — unverified claim risk (P-3) |
| Specificity | 3/10 | Plan names patterns ("Cmd+K palette", "3D graph") without acceptance criteria per surface |
| Design-token alignment | 8/10 | `DESIGN.md` + `scripts/gen_tokens.py` already enforce semantic tokens; plan §33 mostly duplicates this (P4) |

Auto-decided (P5 explicit, P4 DRY): reuse `DESIGN.md` tokens and existing
state patterns; do not build OPFS/PWA/3D-graph showcase items. Taste
decision T-1: GIF/video walkthrough vs live deploy as primary proof
(surfaced at gate).

## Phase 2.5 — DX Review (primary reviewer; dual voice pending)

Product type: full-stack app + API platform. Persona: evaluating
engineer/hiring manager. **TTHW today: ~5 min claimed** (`pnpm install` +
`pnpm demo`) but requires Node 22.22.1+, pnpm, Python 3.12, uv preinstalled —
realistically 10–20 min with toolchain setup, and PDF needs Playwright
Chromium on top. Target: **<60s to proof** (live link/GIF), <5 min to local demo.

| DX dimension | Score | Finding |
| --- | --- | --- |
| Getting started | 6/10 | `pnpm demo` is genuinely good (seeded, mock LLM, no keys); toolchain prerequisites are the friction |
| Error messages | ?/10 | Unverified — `scripts/demo.mjs` preflight behavior not yet exercised this session; must test before claiming |
| API/CLI naming | 8/10 | `dev:web`/`dev:be`/`demo` conventions documented; bare `pnpm dev` trap is documented in AGENTS.md |
| Docs findability | 7/10 | README + AGENTS.md + docs index strong; but contradictory numbers/license undermine trust (FM-1) |
| Upgrade path | 6/10 | Alembic expand-contract culture + rollback proof; no SDK changelog |
| Dev environment | 5/10 | No devcontainer; four compose files exist but local story is scripts, not containers |
| Examples | 7/10 | Demo seed populates every UI-read table — unusually complete |
| Escape hatches | 7/10 | `--reset/--no-seed/--api-only/--web-only` flags on demo |

DX mode: POLISH. Auto-decided: keep `pnpm demo` as the local path (P5);
add preflight errors with problem+cause+fix (P1); no docs-site build for
showcase (P3) — README is the docs site a visitor actually reads.

### CLAUDE SUBAGENT (design + DX — independent review)

DESIGN (10 findings): P0 no showcase first screen (visitor hits login;
nothing answers "what/why/try it" in 5s — fix: unauthenticated entry with
value prop + 3 proof points + demo CTA before any in-app UX); P0 original
plan specifies nothing testable (no acceptance criteria — partially stale
against this file, substance stands); P0 "complete" is inventory, not the
visitor's job (evaluate competence <2 min) — cut to 3 journeys. P1: fake
20%/80% progress contradicts repo honesty rules — tie progress to real
artifacts; missing states are the product (23/25 writers silent-partial
search is the flagship instance); **WCAG AAA 7:1 fails on own tokens**
(subagent-measured: muted ≈6.1:1, dim ≈5.3:1, white-on-action ≈6.3:1) —
claim AA honestly or retokenize; generative UI has no trust model (closed
typed registry + citations + confirm required); 3D graph is demo candy
hiding the specific hard-problems story. P2: OPFS/i18n/kanban decisions
casual; two contradictory first-run experiences (seeded demo vs empty
onboarding) need named personas.

DX (9 findings): P0 "five-minute demo" unproven + precondition-heavy (no
devcontainer, no doctor/preflight, cold-clone never timed); P0 no deployed
thing to showcase. P1: error messages good-to-misleading (CSP silent fail,
Playwright 503 buried, README:87 ".env" claim contradicts AGENTS.md §1
`load_dotenv` — verified by primary); docs unfindable in 2 min (522 files,
link at line 259/271, self-contradictions); upgrade path unspecified while
generators multiply; Windows is de-facto platform (PowerShell `verify:pg`,
xdist crashes) but docs pretend otherwise. P2: 2h36m feedback loop needs
tiered gates; quickstart tells readers to export literal CI secrets;
Storybook/SDK/docs-site duplicate existing surfaces.

```
DESIGN/DX DUAL VOICES — CONSENSUS TABLE:
═══════════════════════════════════════════════════════════════
  Dimension                           Primary  Subagent  Codex
  ──────────────────────────────────── ─────── ─────── ─────
  1. Hierarchy serves visitor?         NO       NO      N/A
  2. States specified?                 NO       NO      N/A
  3. Journey emotional arc sound?      PARTIAL  NO      N/A
  4. Specific vs generic?              GENERIC  GENERIC N/A
  5. DX getting started <5 min?        UNPROVEN UNPROVEN N/A
  6. Docs trustworthy?                 NO       NO      N/A
  7. Upgrade path safe?                PARTIAL  NO      N/A
═══════════════════════════════════════════════════════════════
```

> **Phase 2/2.5 complete.** Subagent: 10 design + 9 DX findings.
> Consensus: primary↔subagent agree on 6/7 dimensions. Passing to Phase 3
> (already drafted above from Eng voice; order note: Eng ran concurrently
> via subagent, its outputs are integrated in Phase 3).

## Phase 3 — Eng Review (primary + subagent; Codex unavailable)

### CLAUDE SUBAGENT (eng — independent review)

Verdict: reject the 52-module plan as scoped. 23 findings. P0s: plan stub
vs. committed plan (partially stale — file has since grown; the ~1,200-item
original lives in the owner's chat, this file carries the evidence + slice);
wrong target architecture for a showcase (single-region managed PG, one
deployable API+web instead of K8s/Istio/SPIFFE/BYOK/Kafka); decomposition
would force `TenantContext`/GUCs/`authorize_workspace` over the wire and
fail open; three execution models compete (queue worker+outbox, Trigger via
`service-call.ts`, Temporal) — pick one, drop Temporal; PgBouncer pooling
mismatch: transaction-local GUCs reset at every transaction boundary, session
mode leaks session-level `SET` state across reused clients, and transaction
mode also breaks prepared statements — benchmark real PG first; read replicas
break read-your-writes silently (RLS zero rows, no exception); test economics
(2h36m serial, xdist unreliable on Windows) need tiered gates, not mutation
testing; semantic prompt caching without tenant+workspace+user+model+pack
in the key is a **cross-tenant PII leak** — no cache until key design reviewed;
every SCIM/connector route multiplies CSRF/auth/CSP allowlist fragility —
needs a parity test like `test_workspace_access_parity.py`; credibility
hygiene (license/SAML/counts) is failing now and beats features.

Primary reviewer agrees on all P0/P1 anchor points and adds the test
diagram below. Disagreement: subagent estimates showcase slice at 3–4 weeks;
primary estimates the *repo-side* slice (hygiene + demo proof + docs) at
2–4 days, with live deploy depending on owner's cloud accounts (human-only
step). → Taste decision T-2 at gate (timeline expectation).

### Architecture (Section 1) — ASCII

```
Showcase slice (kept)                Enterprise plan (deferred)
─────────────────────                ─────────────────────────
Browser ──► Next.js 15 ──REST/SSE──► FastAPI ──► PG (managed, single region)
                                  │      ├────► queue worker + outbox (existing)
                                  │      ├────► Trigger tasks via service-call.ts (existing, only path)
                                  │      └────► ReAct loop + QA gate (existing, in-process)
CI: scoped fast gate (PR) + nightly full serial
Deferred: K8s/Istio/SPIFFE · Kafka/Debezium/Merkle · Temporal sagas ·
BYOK KMS · gVisor · SCIM server · 10 ATS connectors · semantic cache ·
read replicas · multi-region — each needs a named trigger (see TODOS)
```

### Test diagram (Section 3) — hero journey codepaths → coverage

| Codepath | Existing coverage | Gap for showcase |
| --- | --- | --- |
| Document upload → chunk/embed → memory search | `test_memory*.py` (service, vector correctness/scoping, write-path parity), `test_document_rag_e2e.py`, `test_golden_retrieval.py` | Profile-import writers without embeddings (23/25) — vector path silently misses; `r15` fixture drift |
| Agent chat (ReAct + QA gate) | `test_react_revival_safety.py`, `test_muse_react_e2e.py`, adversarial | None blocking |
| Approval gate (HITL) | `test_approval*.py`, `test_final_approval_remediation.py` | None blocking |
| Resume compile PDF | `test_resume_flow.py`, `test_p1_resume.py` | 503 without Playwright Chromium — demo preflight must say so |
| Workspace authz | `test_workspace_access_parity.py` | Model for a future CSRF/auth/CSP parity test (only if new routes added) |
| Demo path itself | e2e launcher specs (`apps/web/e2e/`) | `pnpm demo` from clean checkout unverified this session S-3 |

### Failure Modes Registry (Eng additions)

| # | Mode | Severity | Mitigation |
| --- | --- | --- | --- |
| FM-4 | PgBouncer pooling mismatch: transaction-local GUCs reset at transaction end under any mode, while session mode leaks session-level `SET` state across clients on a reused connection; transaction mode also breaks prepared statements | Critical | No PgBouncer for showcase; if adopted, choose a pooling mode only after a GUC-survival and prepared-statement test proves no cross-client leakage |
| FM-5 | Read replica serves stale row to write-then-read flows (supersede, invite, approval) | Critical | No replicas; consistency routing + lag-injection test required first |
| FM-6 | Semantic cache key omits tenant/workspace → cross-tenant PII answer | Critical | No semantic cache in showcase scope |
| FM-7 | New public route missing from CSRF/auth allowlists → 403, or blanket skip exempts future endpoints | High | Parity test before any new route; never blanket-skip (AGENTS.md) |
| FM-8 | Redis down → rate limiter fails open (by design) during auth brute-force | Medium | Confirm alarm/metric exists; document as accepted degraded mode |

### NOT in scope (Phase 3)

Everything in the deferred box of the ASCII diagram, plus: RLAIF/RLHF/DSPy
auto-tuning (poisoning/scope-drift risk vs QA gate), mutation testing on the
full suite, SBOM-as-security-theatre without a patch SLA.

> **Phase 3 complete.** Codex: unavailable. Claude subagent: 23 issues
> (9 P0). Consensus: primary↔subagent agree on architecture/test/security
> anchors; timeline disagreement → T-2 at gate. Passing to Phase 4 gate
> after Design+DX voice lands.

## Decision Audit Trail

| # | Phase | Decision | Classification | Principle | Rationale | Rejected |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | 0 | Codex voice unavailable; proceed subagent-only, tagged | Mechanical | P6 bias to action | Binary missing on this machine; blocking would strand the review | Abort review |
| 1 | CEO | Mode = SELECTIVE EXPANSION; full 24-phase plan rejected for showcase | Taste→UC-1 | P1+P2/P3 | Visitor verifies in 60s; 1,200 items invisible | Option A/C |
| 2 | CEO | Audience = hiring evaluator, not enterprise buyer | User Challenge | P3 pragmatic | README audience vs Phases 0–23 audience contradict | Enterprise buyer |
| 3 | CEO | Alternatives table: showcase slice (B) over freeze-only (C) | Mechanical | P1 completeness | C leaves claims unproven (7/10) | C docs-only |
| 4 | Design | Reuse DESIGN.md tokens + existing state patterns; no OPFS/PWA/3D for showcase | Mechanical | P4 DRY, P5 explicit | Tokens/generators exist; new surfaces duplicate | Build per plan §33/§44 |
| 5 | Design | Drop "WCAG AAA" claim unless retokenized+audit | User Challenge | P1 completeness | Own tokens ≈6.1:1 muted (subagent-measured) | Print AAA |
| 6 | DX | Keep `pnpm demo`; add doctor/preflight; honest timed number | Mechanical | P5, P1 | Demo is a real asset; "5-min" unmeasured | Devcontainer-first |
| 7 | DX | No docs site / Storybook for showcase; README hub + contradiction fixes | Mechanical | P3, P4 | 522 files contradicting each other; site industrializes confusion | Docusaurus build |
| 8 | Eng | Single-region managed PG; no K8s/Istio/SPIFFE/Kafka/Temporal/read-replicas/semantic-cache | Mechanical | P5 explicit | Each demands ops nobody staffs; replicas+cache break core invariants (FM-4/5/6) | Plan Phases 0/5/6 |
| 9 | Eng | Tiered test gates (scoped PR / nightly full serial); no full-suite mutation | Mechanical | P3 pragmatic | 2h36m serial already; xdist unreliable on Windows | Mutation in CI now |
| 10 | Eng | Hygiene pass (license, counts, SAML, .env) before any new module code | Mechanical | P2 boil lakes (blast radius = README claims) | Reviewer finds contradictions in 5 min (Eng #22) | Features first |

## Cross-phase themes

- **Theme: verifiability over breadth** — CEO, Design, DX, Eng all flag the
  same thing independently: claims exceed what a visitor can check.
  High-confidence signal.
- **Theme: contradictions are the #1 showcase risk** — license, ADR count,
  SAML wiring, `.env` loading named by 3 of 4 voices.
- **Theme: the embedding gap (23/25 writers)** — CEO hero-journey, Design
  missing-states, Eng edge-cases all converge on it.

## Showcase slice — Definition of Done (aggregated tasks)

- [x] **S-1 Hygiene pass (done 2026-12-09)** — LICENSE (MIT) wins; README
  footer aligned. ADR count confirmed 48 real + index. SAML verified wired
  in `routers/auth.py`; AGENTS.md corrected. README `.env` claim fixed vs
  `load_dotenv` at import. Files: `README.md`, `AGENTS.md`.
- [x] **S-2 Proof above the fold (done, recording form)** — 44s demo GIF
  recorded from the seeded demo (`docs/screenshots/demo.gif`), embedded in
  README + linked from case study; landing hero gained a "Try the demo
  workspace" link to `/login`. Live URL still pending S-8.
- [x] **S-3 Demo doctor (done; cold-run timing still open)** — `pnpm demo`
  now preflights Node ≥20, uv/pnpm on PATH, installed deps, exact fix per
  failure; `--doctor` runs checks only. Verified: `node scripts/demo.mjs
  --doctor` → OK on this machine. Cold-start timing not yet measured —
  "≈5 min" in README remains a claim to measure (see TODOS.md).
- [x] **S-4 Case-study 1-pager (done)** — `docs/showcase-case-study.md`,
  linked from README header/footer and plan.
- [x] **S-5 Embedding gap (phase-1 fix done)** — `build_memory` now embeds
  best-effort when `embedding=` is absent (validate-first, 3s broad-except,
  EEO carve-out); vault-sync passes its vector explicitly. Tests:
  `test_build_memory_embedding.py` (5) + parity suite (63 passed with it).
  Remaining: backfill job for pre-fix rows + `embeddings`-table parity
  (see TODOS.md). **Update 2026-12-09:** parity upsert landed in
  `build_memory` and the backfill script shipped
  (`apps/api/scripts/backfill_memory_embeddings.py`; CLI dry-run against the
  seeded `demo.db` scanned 6 vectorless rows, wrote nothing). **Update
  2026-12-26:** backfill hardened for per-row locking, verified PostgreSQL
  RLS scope, explicit scope predicates, primary-index publication, and
  clearing `embedding` on failure with split skip counters
  (`test_memory_embedding_backfill.py`, 18 passed serial).
- [x] **S-6 Scoped verification (partial, measured)** — `test_workspace_access_parity.py`:
  43 passed (125s, serial, sqlite env per AGENTS.md). Doctor + syntax check
  pass. Markdownlint clean on all touched docs. Full-suite and typecheck
  runs NOT claimed — run scoped suites per area as needed.
- [x] **S-7 Screenshots + badges (done)** — 5 screenshots regenerated from
  the seeded demo via Playwright (dashboard, memory, agents, resume,
  applications; pre-existing knowledge-graph kept); CI/license badges in
  README header.
- [ ] **S-8 Deploy (single region, managed) — runbook done, execution waits
  on owner** — `docs/showcase-deploy.md` written (managed PG, existing
  Dockerfiles, migration/seed guards, CSP origin note, rollback). Actual
  deploy needs owner's cloud accounts/secrets; no live URL claimed until then.

## Deferred to TODOS.md (with triggers)

Multi-region K8s/Istio/SPIFFE (trigger: funded team + on-call) · SCIM server
(named enterprise customer) · BYOK KMS (regulated customer + escrow drill) ·
Kafka/Debezium/Merkle audit (second real consumer) · Temporal sagas (pick
one execution model first) · 10 ATS connectors (1–2 proven e2e first) ·
semantic prompt cache (measured need + tenant-keyed design review) · read
replicas (lag SLO + injection test) · i18n/RTL/PWA (proven demand) · RLAIF/
DSPy (human-approved prompts only) · mutation testing (changed-modules,
sampled).

## GSTACK REVIEW REPORT

| Review | Score / status |
| --- | --- |
| CEO | SELECTIVE EXPANSION; premises P-1/P-5 rejected → UC-1/UC-2 at gate |
| Design | 5/10 completeness; AAA claim rejected → UC-3 at gate |
| DX | POLISH mode; TTHW unproven, target <60s to proof / <5 min local |
| Eng | Reject as scoped; slice = S-1…S-8; FM-4/5/6 critical if deferred items built naively |
| Voices | Codex unavailable (all phases); Claude subagents 12 CEO + 10 design + 9 DX + 23 eng findings |

## Implementation delta — approved plan A executed (2026-12-09)

Second autoplan pass over the full 52-module blueprint (4 parallel audit
agents; CEO → Design → DX → Eng; gate approved as-is by the owner), then
implemented locally on `showcase-completion`. Measured verification this
session (serial, scoped; no full-suite claim):

- **Sprint 0 (FM-9/FM-10):** approval `decide()` fails closed with 403 on
  HMAC mismatch or stripped tag (`services/approval.py`); tamper tests
  fail-before/pass-after. `execute_code_sandbox` gated off by default
  (`CODE_EXECUTION_ENABLED=false`, timeout clamped to 30s when enabled);
  tool description regenerated. Suites: approval + recheck + tool registry
  23 passed.
- **Sprint 1:** demo doctor warns (not fails) when Playwright Chromium is
  missing; login page shows the seeded demo account and hides dead SSO
  buttons in demo mode (signup likewise); SAML copy claim removed from
  login. Global search provenance corrected to keyword-only at the service
  layer (the HTTP response model strips provenance/lineage, so no client
  ever saw the false stamp). Fake-success removed: notifications stay
  `pending` (no provider dispatch in `send()`), marketplace actions return
  `not_executed`, billing UI surfaces the invoice-stub note. Suites:
  search/notifications/marketplace 48+13 passed; web typecheck clean.
- **Sprint 2:** CONTRIBUTING/CODEOWNERS/`.env.example`/Makefile/SDK
  defaults/Setup.md/token docs corrected to measured current state;
  i18n doc bannered PLANNED-NOT-IMPLEMENTED; EXECUTION-STATUS bannered
  superseded; `deploy.yml` header rewritten to current blockers; K8s API
  deployment wires `JWT_SECRET`/`ENCRYPTION_KEY` from `vaeloom-app-secret`;
  dead `sonar-project.properties` removed (no workflow ran it).
- **Sprint 3:** r15 reconciled (fixture was right; golden suite 2 passed,
  stale AGENTS.md gap removed); embedding backfill script + tests (above);
  `notifications` route added to the route manifest (+nav, jest 5 passed);
  `testing/accessibility` no longer false-green (correct public routes,
  load failures and login redirects are critical, workspace routes only
  with `A11Y_WORKSPACE_ID`).
- **Still open at that point:** S-8 live deploy (owner cloud accounts);
  cold `pnpm demo` timing; screenshots. All three were then completed
  except the credential-gated deploy execution — see addendum below.

## Addendum — remaining items completed (2026-12-10)

- **Cold timing measured:** `pnpm demo --reset` (fresh seeded DB, deps
  preinstalled) launch to ready banner = **102.8s**; README/TODOS claim
  updated with that exact protocol (supersedes the earlier 20.3s figure,
  whose protocol was unstated).
- **Screenshots complete:** chat, jobs, search, onboarding, landing,
  mobile-onboarding captured from the seeded demo and visually verified;
  knowledge-graph regenerated (real graph tab).
  `scripts/capture_screenshots.py` is tracked via a `.gitignore`
  exception (seeded-demo credentials only).
- **Docker images actually build and run:** `apps/web/Dockerfile` fixed
  (monorepo standalone `CMD`/`static`/`public` paths — was
  `node server.js` at the wrong root); built locally and smoked
  (`/login` 200, static chunk 200). `apps/api/Dockerfile` fixed twice:
  `alembic.ini` copied into the image (CMD previously died with
  "No 'script_location' key") and apt switched to HTTPS sources;
  `email-validator` moved from the dev extra to main dependencies
  (`schemas/auth.py` imports it at runtime — the image was unimportable
  without it; `uv.lock` updated). Rebuilt image verified:
  `from api.main import app` OK (48 routes), `alembic current` resolves
  config and fails only on the absent database connection, as expected
  without Postgres. Stale `infra/docker/{api,web,ai-service}.Dockerfile`
  deleted (CI/compose use `apps/*/Dockerfile`).
- **Deploy pipeline:** `build-and-push` now `needs: [terraform-plan]`;
  header blockers rewritten to current truth; prod compose validates
  (`docker compose config` exit 0 with template env).
- **Still genuinely open:** only the credential-gated S-8 execution
  itself (provision managed Postgres, set deploy-env secrets, migrate,
  seed, publish the URL). No live URL is claimed anywhere until then.
