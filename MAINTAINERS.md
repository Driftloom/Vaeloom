# Maintainers

This file lists the maintainers of `Driftloom/Vaeloom` and how releases are
managed.

## Project Maintainers

| Name                         | Role            | Area                                         | Contact                                                                                                   |
| ---------------------------- | --------------- | -------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| Bappadala Rohith Kumar Naidu | Lead Maintainer | Architecture, API, Web, Infrastructure, Docs | [GitHub Issues](https://github.com/Driftloom/Vaeloom/issues) (security: see [SECURITY.md](./SECURITY.md)) |

## Governance

- Changes land on `master` via pull requests with required CI checks green.
- Security issues must be reported through
  [GitHub Private Vulnerability Reporting](https://github.com/Driftloom/Vaeloom/security/advisories/new),
  never in public issues.

## Release Process

### Versioning

Vaeloom follows [Semantic Versioning 2.0.0](https://semver.org/):

- **MAJOR** — breaking changes to public APIs or data formats
- **MINOR** — new features, backward-compatible
- **PATCH** — bug fixes and security patches

_(Note: `apps/api` is on `0.2.0`; workspace web/SDK/helper packages remain on
`0.1.0` until a unified version bump.)_

### Release Steps

1. Ensure CI checks (`CI`, `API CI`, `Frontend CI`, `Security Scan`,
   `Accessibility Audit`) pass on `master`. Note two path-filtered workflows:
   - `Security Audit` skips Markdown-only pushes to `master`
     (`.github/workflows/security-audit.yml`). Check the last applicable run on
     `master` or trigger it manually via `gh workflow run security-audit.yml`
     (Actions → **Security Audit** → **Run workflow**).
   - `Docs Validation` runs only on PRs touching `specs/**`, `docs/**`,
     `evidence/**`, `scripts/check_doc_links.py`, or `README.md` (not on pushes
     to `master`). If a release PR does not touch those paths, run
     `python scripts/check_doc_links.py` locally or confirm the last PR that
     triggered it passed; if it changes `.vale.ini` or `.markdownlint.json`, run
     `vale specs docs` and
     `npx markdownlint-cli2 "specs/**/*.md" "docs/**/*.md"` directly to validate
     the new config.
2. Roll `CHANGELOG.md` from `[Unreleased]` into the release heading and align
   version numbers across `apps/api/pyproject.toml`, `package.json` manifests,
   `settings.service_version` in `apps/api/src/api/config.py`, `SERVICE_VERSION`
   overrides in `docker-compose.yml`, and the committed OpenAPI spec
   (`pnpm gen:openapi`).
3. Open a release PR to `master` and merge once green.
4. Tag the merge commit (e.g. `v0.2.0-rc.2` or `v0.2.0`) and push the tag.
5. `.github/workflows/release.yml` generates an SPDX SBOM, builds and pushes
   lowercase GHCR images (`ghcr.io/driftloom/vaeloom-api` and
   `ghcr.io/driftloom/vaeloom-web`), attests provenance, and creates the GitHub
   Release (automatically marking `-rc.*` / hyphenated tags as pre-releases).
