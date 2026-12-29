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

- [x] Single-region deploy per `docs/showcase-deploy.md` (S-8, verified
      2026-12-29): web live on Vercel (`https://vaeloom.vercel.app`, same-origin
      proxy via `INTERNAL_API_URL`), API live on Render Free
      (`https://vaeloom.onrender.com`, `/health` 200 and `/health/ready` 200
      with `database: ok` and `redis: ok`), Supabase PostgreSQL 16 + pgvector
      migrated to `0082 (head)`, Upstash Redis, Infisical `prod` → Render Secret
      Sync, and Sentry verified end-to-end (`VAELOOM-API-1`, `VAELOOM-API-2`,
      `VAELOOM-WEB-1` — all resolved). Optional demo account seeding remains
      operator-run from checkout with `ALLOW_REMOTE_SEED=1`. RLS/index cleanup
      (`0081`–`0082`) merged in PR #141 and applied live.
- [x] Timed `pnpm demo` (measured 2026-12-10): `--reset` (fresh seeded DB, deps
      preinstalled) login-ready in 102.8s on the dev machine (launch → ready
      banner); README claim updated with that protocol. First-clone install time
      unmeasured.
- [x] Screenshots for chat, jobs, search, onboarding, and mobile viewports;
      knowledge-graph shot regenerated (recorded 2026-12-09/10 from the seeded
      demo via `scripts/capture_screenshots.py`, tracked by .gitignore
      exception; rerun pattern in `docs/showcase-deploy.md` step 7).
- [x] Backfill seeded `demo.db` vector & chunk tables (completed 2026-12-10):
      `apps/api/scripts/seed.py` seeds 2 `DocumentChunk` rows, 8 `Embedding`
      rows, and populates `embedding` + `vector_id` across all 6 `Memory` rows.
- [x] Embedding backfill (done 2026-12-09; hardened 2026-12-26): `build_memory`
      parity upsert landed with the CodeRabbit-fix commit;
      `apps/api/scripts/backfill_memory_embeddings.py` re-reads each candidate
      under row lock, applies verified PostgreSQL RLS scope (tenant +
      workspace), publishes to the primary index, and clears `embedding` on
      provider/publish failure so rows stay retryable. Counters split
      `skipped_no_vector` / `skipped_publish_failed` / `skipped_ineligible`
      (`test_memory_embedding_backfill.py`, 18 passed serial). Earlier
      2026-12-10 run against seeded `demo.db` embedded 6 rows on SQLite, where
      the PG vector store cannot publish.
- [ ] Embedding parity pass for any legacy column-only rows: publish rows with
      `embedding NOT NULL` but absent from the `embeddings` index (left only by
      pre-2026-12-26 backfill runs on PostgreSQL/Qdrant). Trigger: first
      PostgreSQL deployment where primary vector search must rank pre-fix rows
      alongside indexed ones; SQLite deployments do not need it.
- [x] Showcase readiness cleanup (Batches S0–S2, completed 2026-12-10):
      quarantined ingestion isolation, zero-vector removal, streaming safety &
      fail-closed QA gate, `--no-server-header` across uvicorn entrypoints,
      gated enterprise UI routes with zero 404s, consolidated Sidebar mode
      switcher, authored `C4-Architecture.md` / `Low-Level-Design.md` /
      `Event-Architecture.md`, cleared `doc_link_baseline.txt`, cleaned dead
      Prisma/NestJS/`undo_redo` remnants, and archived 27 root agent stubs into
      `archive/agents/` (keeping `agents/career-agent`).
