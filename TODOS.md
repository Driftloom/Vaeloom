# TODOS — deferred enterprise scope (with triggers)

Items deferred by the showcase-completion autoplan review
([plan](docs/showcase-completion-plan.md)). Each item enters scope only when its
trigger fires — not before.

| Item                                                 | Trigger to start                                                                                                                                                                                     |
| ---------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Multi-region K8s + Istio + SPIFFE/SPIRE              | Funded team with on-call rotation                                                                                                                                                                    |
| SCIM 2.0 provisioning server                         | Named enterprise customer requiring Okta/Azure AD provisioning                                                                                                                                       |
| BYOK (AWS/GCP KMS, Vault)                            | Regulated customer + key-escrow restore drill proven                                                                                                                                                 |
| Kafka/Debezium/Merkle audit stream                   | Second real event consumer exists (Postgres outbox is enough until then)                                                                                                                             |
| Temporal durable workflows/sagas                     | One execution model chosen first (queue worker vs Trigger vs Temporal)                                                                                                                               |
| PgBouncer                                            | Real-PG benchmark + transaction-mode GUC-survival test                                                                                                                                               |
| Read replicas                                        | Lag SLO + consistency routing + lag-injection test                                                                                                                                                   |
| Semantic prompt cache                                | Measured hit-rate need + tenant/workspace/user/model/pack key design review                                                                                                                          |
| 10 ATS/HRIS connectors                               | 1–2 connectors proven end-to-end (auth → sync → webhook → error path)                                                                                                                                |
| Background-check vendors (Checkr/HireRight/Sterling) | Paying customer with FCRA workflow owner                                                                                                                                                             |
| Stripe/Metronome metered billing                     | First paying workspace                                                                                                                                                                               |
| i18n (8 locales) + RTL, PWA/OPFS offline             | Proven user demand; mobile analytics justify it                                                                                                                                                      |
| WCAG 2.1 AAA program                                 | Retokenize muted/dim/action/pills to ≥7:1 and audit (currently ≈6.1:1)                                                                                                                               |
| RLAIF/RLHF/DSPy prompt optimization                  | Human-approved prompt changes only; eval gate per change                                                                                                                                             |
| Mutation testing                                     | Changed-modules, sampled — never full-suite by default                                                                                                                                               |
| Real code-executor isolation (gVisor/container)      | Code execution needed beyond local dev; until then the host-subprocess executor (permission + approval checks only, no OS isolation) must stay unavailable outside a disposable/isolated environment |
| 12 enterprise talent agents (blueprint Module 12)    | Named enterprise customer + per-agent golden eval set; none exist in code today (0/12)                                                                                                               |

## Showcase slice still open

- [ ] Single-region deploy per `docs/showcase-deploy.md`: managed Postgres +
      API + web, seeded demo account (S-8; needs owner's cloud accounts/secrets
      — runbook is done, execution is the human step)
- [x] Timed `pnpm demo` (measured 2026-12-09): `--reset` login-ready in 20.3s
      warm (deps installed) on the dev machine; README/case-study claim updated
      with that scope. First-clone install time unmeasured.
- [x] Screenshots for chat, jobs, search, onboarding, and mobile viewports;
      knowledge-graph shot regenerated (all recorded 2026-12-09 from the seeded
      demo). Capture tooling stays local per the repo ignore rule (`.gitignore`:
      `scripts/capture_*.py`); rerun pattern is documented in
      `docs/showcase-deploy.md` step 7.
- [x] Embedding backfill (done 2026-12-09): `build_memory` parity upsert landed
      with the CodeRabbit-fix commit; backfill script
      `apps/api/scripts/backfill_memory_embeddings.py` (+7 tests). Executed
      against the seeded `demo.db` 2026-12-10: 6 rows embedded (column kept;
      index publish reports `unpublished` on SQLite where the PG store
      cannot write — those rows remain searchable via the cosine fallback).
- [ ] Embedding parity pass for column-only rows: publish rows with
      `embedding NOT NULL` but absent from the `embeddings` index (the
      backfill's `unpublished` set on PostgreSQL/Qdrant). Trigger: first
      PostgreSQL deployment where primary vector search must rank pre-fix
      rows alongside indexed ones; SQLite deployments do not need it.
