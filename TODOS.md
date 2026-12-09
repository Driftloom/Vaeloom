# TODOS — deferred enterprise scope (with triggers)

Items deferred by the showcase-completion autoplan review
([plan](docs/showcase-completion-plan.md)). Each item enters scope only when its
trigger fires — not before.

| Item                                                 | Trigger to start                                                            |
| ---------------------------------------------------- | --------------------------------------------------------------------------- |
| Multi-region K8s + Istio + SPIFFE/SPIRE              | Funded team with on-call rotation                                           |
| SCIM 2.0 provisioning server                         | Named enterprise customer requiring Okta/Azure AD provisioning              |
| BYOK (AWS/GCP KMS, Vault)                            | Regulated customer + key-escrow restore drill proven                        |
| Kafka/Debezium/Merkle audit stream                   | Second real event consumer exists (Postgres outbox is enough until then)    |
| Temporal durable workflows/sagas                     | One execution model chosen first (queue worker vs Trigger vs Temporal)      |
| PgBouncer                                            | Real-PG benchmark + transaction-mode GUC-survival test                      |
| Read replicas                                        | Lag SLO + consistency routing + lag-injection test                          |
| Semantic prompt cache                                | Measured hit-rate need + tenant/workspace/user/model/pack key design review |
| 10 ATS/HRIS connectors                               | 1–2 connectors proven end-to-end (auth → sync → webhook → error path)       |
| Background-check vendors (Checkr/HireRight/Sterling) | Paying customer with FCRA workflow owner                                    |
| Stripe/Metronome metered billing                     | First paying workspace                                                      |
| i18n (8 locales) + RTL, PWA/OPFS offline             | Proven user demand; mobile analytics justify it                             |
| WCAG 2.1 AAA program                                 | Retokenize muted/dim/action/pills to ≥7:1 and audit (currently ≈6.1:1)      |
| RLAIF/RLHF/DSPy prompt optimization                  | Human-approved prompt changes only; eval gate per change                    |
| Mutation testing                                     | Changed-modules, sampled — never full-suite by default                      |

## Showcase slice still open

- [ ] Single-region deploy per `docs/showcase-deploy.md`: managed Postgres +
      API + web, seeded demo account (S-8; needs owner's cloud accounts/secrets
      — runbook is done, execution is the human step)
- [ ] Time a cold `pnpm demo` run and publish the measured number, or drop "≈5
      min" (S-3 remainder)
- [ ] Embedding backfill job for pre-2026-12-09 vectorless rows +
      `embeddings`-table parity upsert (S-5 phase 2; new writes embed in
      `build_memory`)
