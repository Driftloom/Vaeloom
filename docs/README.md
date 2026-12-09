# Vaeloom Documentation Portal

An index of what is actually in this tree. Every link below resolves to a file
that exists; the per-area counts come from the working tree at the time of
writing (`Get-ChildItem docs -Recurse -Filter *.md`).

## The four tiers

| Tier | Path | What it holds |
| --- | --- | --- |
| Specifications | [`specs/`](../specs/) | Authoritative contracts: phase contracts, OpenAPI, error standards |
| Documentation | [`docs/`](./) | Human-facing guides, architecture explanations, ADRs, runbooks |
| Evidence | [`evidence/`](../evidence/) | Historical phase execution trails, gate scorecards, DR drill logs |
| Archive | [`archive/`](../archive/) | Point-in-time audits and superseded monoliths, kept for reference |

Start at [`specs/phase-contracts/00-master-index.md`](../specs/phase-contracts/00-master-index.md)
for the governing contracts, and
[`specs/phase-contracts/EXECUTION-STATUS.md`](../specs/phase-contracts/EXECUTION-STATUS.md)
for where execution stands.

## Core references

| Document | What it answers |
| --- | --- |
| [ARCHITECTURE.md](ARCHITECTURE.md) | How the system is put together |
| [API_REFERENCE.md](API_REFERENCE.md) | What the API exposes |
| [GLOSSARY.md](GLOSSARY.md) | What the domain terms mean |
| [ROADMAP.md](ROADMAP.md) | What is planned next |
| [DOCUMENTATION-MAP.md](DOCUMENTATION-MAP.md) | Which document to read for which question |
| [adr/README.md](adr/README.md) | 48 Architecture Decision Records and the reasoning behind them |
| [coding-guidelines/GUIDELINES.md](coding-guidelines/GUIDELINES.md) | The working agreements this repository is built under |
| [coding-guidelines/EXAMPLES.md](coding-guidelines/EXAMPLES.md) | Worked wrong/right pairs from real incidents here |
| [engineering/Coding-Standards.md](engineering/Coding-Standards.md) | Language-level standards |
| [security/RLS-SERVICE-POLICY-EXPOSURE.md](security/RLS-SERVICE-POLICY-EXPOSURE.md) | Which tables rely on app-layer scoping, and why |
| [verification/repository-file-inventory.md](verification/repository-file-inventory.md) | Generated inventory snapshot (point-in-time) |

## Areas

Each area below has its own entry point. The count is Markdown files in that
directory, including its subdirectories.

| Area | Files | Entry point |
| --- | ---: | --- |
| Audits | 141 | [Audits/](Audits/) — point-in-time audits and closures |
| Architecture decisions | 49 | [adr/README.md](adr/README.md) |
| Design system | 42 | [design-system/](design-system/) |
| Verification | 28 | [verification/](verification/) |
| Frontend | 26 | [frontend/](frontend/) |
| Backend | 23 | [backend/README.md](backend/README.md) |
| Operations | 22 | [operations/README.md](operations/README.md) |
| AI and agents | 21 | [ai/README.md](ai/README.md) |
| Architecture | 20 | [architecture/README.md](architecture/README.md) |
| Product | 15 | [product/README.md](product/README.md) |
| Security | 14 | [security/README.md](security/README.md) |
| DevOps | 13 | [devops/README.md](devops/README.md) |
| Engineering | 11 | [engineering/README.md](engineering/README.md) |
| Testing | 11 | [testing/README.md](testing/README.md) |
| Plans | 10 | [plans/](plans/) — delivery plans, including [archive/](plans/archive/) |
| Developer experience | 9 | [developer-experience/](developer-experience/) |
| Database | 7 | [database/README.md](database/README.md) |
| Temporal | 5 | [temporal/README.md](temporal/README.md) |
| Agents | 3 | [agents/README.md](agents/README.md) |
| MCP | 3 | [mcp/](mcp/) |
| Project | 3 | [project/README.md](project/README.md) |
| Enterprise | 2 | [enterprise/README.md](enterprise/README.md) |
| PIOS blueprint | 2 | [pios-blueprint/README.md](pios-blueprint/README.md) |
| Contributing | 1 | [contributing/README.md](contributing/README.md) |
| Guides | 1 | [guides/README.md](guides/README.md) |
| Phases | 1 | [phases/README.md](phases/README.md) |
| Prompts | 1 | [prompts/README.md](prompts/README.md) |
| Build prompts | 1 | [build-prompts/README.md](build-prompts/README.md) |

Sixteen further Markdown files sit at the top level of `docs/`, including
[admin.md](admin.md), [DEPLOYMENT_RUNBOOK.md](DEPLOYMENT_RUNBOOK.md),
[DISASTER_RECOVERY.md](DISASTER_RECOVERY.md),
[DEVELOPER_ONBOARDING.md](DEVELOPER_ONBOARDING.md),
[SDK-Documentation.md](SDK-Documentation.md), [SUPPORT.md](SUPPORT.md),
[usage-guide.md](usage-guide.md), [template.md](template.md) and
[ENT-Backlog.md](ENT-Backlog.md).

## Repository-level documents

| Document | What it covers |
| --- | --- |
| [`README.md`](../README.md) | What this project is, and how to run it |
| [`AGENTS.md`](../AGENTS.md) | Operational instructions for agents working here |
| [`CONTRIBUTING.md`](../CONTRIBUTING.md) | How to contribute |
| [`SECURITY.md`](../SECURITY.md) | Disclosure policy |
| [`CHANGELOG.md`](../CHANGELOG.md) | Release history |
| [`specs/api/openapi.yaml`](../specs/api/openapi.yaml) | The generated OpenAPI contract |

## Keeping this page true

This index lists directories and entry points that exist. When an area gains or
loses its entry point, update the row. Do not add a link to a document that has
not been written: a portal that promises documents it does not have is worse
than a short one, because the first link a reviewer clicks is dead.
