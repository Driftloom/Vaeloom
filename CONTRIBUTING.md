# Contributing to Vaeloom

Thank you for your interest in contributing to Vaeloom! We welcome contributions
from everyone. By participating in this project, you agree to abide by our
[Code of Conduct](CODE_OF_CONDUCT.md).

## Table of Contents

- [Getting Started](#getting-started)
- [Development Setup](#development-setup)
- [Project Structure](#project-structure)
- [Coding Standards](#coding-standards)
- [Commit Conventions](#commit-conventions)
- [Pull Request Process](#pull-request-process)
- [Testing Requirements](#testing-requirements)
- [Documentation Requirements](#documentation-requirements)
- [Review Process](#review-process)

## Getting Started

### Prerequisites

- **Node.js** >= 22.22.1 (use the version pinned in `.nvmrc`)
- **pnpm** >= 9.0.0
- **Docker** & **Docker Compose** — optional. Only the full local stack
  (`docker compose up`) needs them; the seeded demo (`pnpm demo`) runs on SQLite
  with a mock LLM and needs no Docker, Redis, or provider keys.
- **Python** >= 3.12 — required for the Python backend (FastAPI). Use
  [`uv`](https://docs.astral.sh/uv/) to manage the venv and run tests — never
  bare `pip`/`venv`/`python` (repo pins 3.12 via `uv python pin 3.12`; `.venv`
  is `uv`-managed).
- **Nx** — workspace task runner, invoked through pnpm scripts (`pnpm dev:web`
  etc.); no global install needed.

## Development Setup

1. **Clone the repository**

   ```bash
   git clone https://github.com/Driftloom/Vaeloom.git
   cd Vaeloom
   ```

2. **Install dependencies**

   ```bash
   pnpm install
   ```

3. **Set up environment variables**

   ```bash
   cp .env.example .env
   # Edit .env with your local configuration
   ```

   > WARNING: `config.py` calls `load_dotenv()` **at import time** for the root
   > `.env` and `apps/api/.env`, so `.env` values _are_ visible to settings.
   > Shell exports win only when exported before launch. Use the
   > **double-underscore** nested names (`DATABASE__URL`, not `DATABASE_URL`)
   > and remember `VAELOOM_TARGET_URL` in `.env` can redirect migrations — see
   > `AGENTS.md` §1 before running anything against a non-local database:
   >
   > ```powershell
   > $env:DATABASE__URL="sqlite+aiosqlite:///./dev.db"
   > $env:VAELOOM_TARGET_URL="sqlite+aiosqlite:///./dev.db"
   > ```
   >
   > `JWT_SECRET` and `ENCRYPTION_KEY` must be **32+ characters** —
   > `validate_settings()` fails fast on short values. Generate fresh ones per
   > machine; never reuse values from a committed `.env`.

4. **Run the seeded demo (fastest path — no Docker, no API keys)**

   ```bash
   uv sync --project apps/api --extra dev   # includes aiosqlite for the SQLite demo
   pnpm demo            # seeds demo.db, starts API :8000 + web :3000
   pnpm demo --doctor   # preflight only: Node/uv/pnpm + per-tool fixes
   ```

   Sign in at <http://localhost:3000/login> with `demo@vaeloom.app` / `demo1234`
   (the login page shows these in demo mode). PDF export additionally needs
   Playwright Chromium: `uv run --project apps/api playwright install chromium`.

5. **Or run the development servers manually** (two terminals)

   ```bash
   pnpm dev:be    # API via uvicorn :8000 (env exports per README "Manual setup")
   pnpm dev:web   # Frontend :3000
   ```

   > WARNING: NEVER run bare `pnpm dev` — it is disabled at the root (fail-fast
   > redirect). Frontend only via `pnpm dev:web`; API only via `pnpm dev:be`.

6. **Optional: full local stack with Docker** (Postgres, Redis, MinIO, Temporal,
   Grafana — 17 services, heavy)

   ```bash
   docker compose up -d
   ```

7. **Verify the setup** — run the scoped suites for what you touched (see
   [Testing Requirements](#testing-requirements) below; the full backend suite
   is a long serial run, not a smoke test).

## Project Structure

```
vaeloom/
├── apps/                   # Application entrypoints
│   ├── api/                # FastAPI Python backend (agents, memory, auth, API)
│   └── web/                # Web application (Next.js 15)
├── packages/               # Shared libraries
│   ├── shared-types/       # TypeScript type definitions
│   ├── ui-kit/             # React component library (hand-written Tailwind primitives)
│   ├── eslint-config/      # Shared ESLint configuration
│   ├── tsconfig/           # Shared TypeScript configuration
│   ├── python-common/      # Common Python utilities
│   ├── plugin-sdk/         # Plugin development kit
│   ├── queue/              # Queue abstraction
│   ├── observability/      # Tracing, metrics, logging
│   └── service-auth/       # Service-to-service auth
├── sdk/                    # Client SDKs
│   ├── typescript/         # TypeScript SDK
│   └── python/             # Python SDK
├── specs/api/openapi.yaml  # Generated OpenAPI contract (regenerate, never hand-edit)
├── infra/                  # Infrastructure
│   ├── kubernetes/         # K8s manifests
│   ├── terraform/          # Terraform modules
│   ├── docker/             # Dockerfiles
│   └── scripts/            # Utility scripts
├── archive/                # Legacy TS integrations/connectors (ADR-048; superseded by apps/api connectors)
├── plugins/                # Official plugins (sentiment, summarizer, translator, word-count, tag-generator)
├── .github/                # GitHub Actions and templates
└── docs/                   # Documentation
```

## Coding Standards

### TypeScript

- **Strict mode** is enabled in `tsconfig.base.json`. Avoid using `any` — prefer
  `unknown` with proper type narrowing.
- All public APIs must be fully typed with explicit return types.

### Python

- Follow [PEP 8](https://peps.python.org/pep-0008/) with a 100-character line
  limit.
- Use type hints for all function signatures and public methods.
- Use Pydantic models for data validation and serialization.
- Follow [FastAPI](https://fastapi.tiangolo.com/) conventions for routers,
  dependencies, and OpenAPI annotations.

### Linting & Formatting

- **ESLint** with the project's shared config (`@vaeloom/eslint-config`)
- **Ruff** for Python linting and formatting
- **Prettier** for TypeScript formatting (run `pnpm format` before committing)
- **Husky** pre-commit hooks run lint-staged automatically

Run the linter on your changes:

```bash
pnpm lint
pnpm format:check
```

## Commit Conventions

We follow [Conventional Commits](https://www.conventionalcommits.org/):

```
<type>(<scope>): <description>

[optional body]

[optional footer]
```

### Types

| Type       | Usage                                                       |
| ---------- | ----------------------------------------------------------- |
| `feat`     | A new feature                                               |
| `fix`      | A bug fix                                                   |
| `chore`    | Build process, tooling, or dependency changes               |
| `docs`     | Documentation only changes                                  |
| `test`     | Adding or updating tests                                    |
| `refactor` | Code change that neither fixes a bug nor adds a feature     |
| `style`    | Formatting, missing semicolons, etc. (no production change) |
| `perf`     | Performance improvement                                     |
| `ci`       | CI/CD configuration changes                                 |
| `security` | Security fix or improvement                                 |

### Scope

Use the package/service name as the scope:

- `feat(auth): add MFA TOTP support`
- `fix(knowledge-graph): resolve community detection O(n²) issue`
- `docs(backend): update API endpoint reference`

### Examples

```
feat(iam): add role hierarchy with permission inheritance

Implement role-based inheritance so that roles can extend parent roles.
Includes cascade permission resolution and cycle detection.

Closes #452
```

```
fix(auth): handle token refresh race condition
```

## Pull Request Process

1. **Fork the repository** and create a feature branch from `master` (the
   default branch; most CI workflows trigger on `master` only).

2. **Branch naming convention:**

   ```
   <type>/<short-description>
   ```

   Examples: `feat/rbac-policy-engine`, `fix/auth-refresh-race`,
   `docs/api-websocket`

3. **Before submitting**, ensure:

   - All tests pass (`pnpm test`)
   - Linting and formatting checks pass (`pnpm lint && pnpm format:check`)
   - TypeScript type checks pass (`pnpm typecheck`)
   - New code includes unit tests (minimum 80% coverage for new files)
   - Commit messages follow conventional commit format

4. **Pull request description template:**

   ```markdown
   ## Summary

   <!-- Brief description of the change -->

   ## Related Issues

   <!-- Closes #123, Implements #456 -->

   ## Type of Change

   - [ ] Bug fix
   - [ ] New feature
   - [ ] Breaking change
   - [ ] Documentation update

   ## Testing

   <!-- Describe tests you added or updated -->

   ## Checklist

   - [ ] I have read the CONTRIBUTING document
   - [ ] My code follows the project's coding standards
   - [ ] I have added tests that prove my fix/feature works
   - [ ] All new and existing tests pass
   - [ ] I have updated the documentation accordingly
   ```

5. **PR Requirements:**

   - All checks must pass (CI, lint, test, typecheck)
   - At least one code owner approval required
   - No merge conflicts with `master`
   - Squash merge preferred — the commit message should match the PR title

## Testing Requirements

- **Unit tests** are **required** for all new code. We use Jest for TypeScript
  and pytest for Python.
- **Integration tests** are required for API endpoints. Tests use SQLite with
  mocked LLM and connector backends.
- **E2E tests** are strongly encouraged for cross-service functionality.
- Aim for **80%+ line coverage** on new code. Coverage gates are enforced in CI.

Run tests:

```bash
# Backend tests: scoped per file/area while iterating (serial is reliable;
# the full serial suite takes hours -- run it in CI, not as a smoke test).
# Inside apps/api omit --project (it is relative to the cwd).
cd apps/api && uv run python -m pytest tests/<path> -q -o addopts=""

# Frontend tests (root-relative; each command starts from the repo root)
pnpm --filter @vaeloom/web test
pnpm --filter @vaeloom/web typecheck

# Never trust a full-suite pass/fail count under -n 4 on Windows (xdist
# crash truncates the run) -- see AGENTS.md "Backend testing".
```

## Documentation Requirements

- All new features and APIs must include corresponding documentation updates.
- Public API endpoints must have OpenAPI annotations.
- Architecture decisions should be recorded as ADRs in `docs/adr/`.
- Use clear, concise language. Follow the [Vale](https://vale.sh/) linter rules
  defined in `.vale.ini`.
- Run the documentation linter: `vale sync && vale docs/`

## Review Process

1. **Author** submits a pull request with a completed description.
2. **Automated checks** run (lint, test, build, typecheck, security scan).
3. **Code owners** are automatically assigned based on the `CODEOWNERS` file.
4. **Reviewers** provide feedback within 2 business days.
5. **Author** addresses feedback and updates the PR.
6. **Approval** — at least one code owner must approve.
7. **Merge** — a maintainer performs a squash merge to `master`.

### Review Guidelines for Reviewers

- Be respectful and constructive. Focus on the code, not the person.
- Explain the reasoning behind suggestions.
- Distinguish between blockers (must fix) and nits (nice to have).
- Approve only when you are satisfied that the change is correct, well-tested,
  and appropriately documented.

Thank you for helping make Vaeloom better!
