# Security Policy

## Supported Versions

| Version | Supported          |
| ------- | ------------------ |
| 0.2.0   | :white_check_mark: |
| < 0.2.0 | :x:                |

Only the latest minor release (`0.2.0`) receives security patches. Older
versions are not supported and users are strongly advised to upgrade.

## Implemented Controls (0.2.0)

- **Multi-tenancy:** Row-Level Security (`FORCE` + policies — 139 policies
  across `public` as of migration `0082`, with 0 unwrapped InitPlan calls and 0
  unindexed foreign keys; tenant/workspace/user GUCs set per transaction via
  `TenantContext` + `set_rls_session_vars`). Policies fail closed on
  tenant/user-scoped tables; 8 scopeless operational tables retain accepted
  `USING (true)` `vaeloom_app` policies from `0053`/`0054` (tracked in
  `dr_drill_runner.py` `ACCEPTED_OPEN_TABLES`).
- **CSRF:** Redis-backed CSRF protection; `csrf.SKIP_PREFIXES` is narrowed to
  `frozenset({"/scim"})`, with individual public auth endpoints enumerated in
  `csrf.SKIP_PATHS` and `auth.PUBLIC_PATHS` (`/csrf-token` included).
- **Network:** IP-allowlist middleware always mounted (no-op when empty),
  hardened CORS (restricted origins/methods/headers), security headers.
- **Auth:** JWT validation fails fast on default secret (32+ chars required);
  API-key rotation, GDPR coverage, data retention enforced.

## Reporting a Vulnerability

We take the security of Vaeloom seriously. If you believe you have found a
security vulnerability, please report it to us as described below.

**Do not report security vulnerabilities through public GitHub issues.**

Instead, please report it privately through
**[GitHub Private Vulnerability Reporting](https://github.com/Driftloom/Vaeloom/security/advisories/new)**.

You should receive an acknowledgement within **48 hours**. If for some reason
you do not, please follow up inside the private advisory thread.

When reporting, please include:

- Type of issue (e.g. XSS, SQL injection, RCE, etc.)
- Full paths of source file(s) related to the manifestation of the issue
- The location of the affected source code (tag/branch/commit or direct URL)
- Any special configuration required to reproduce the issue
- Step-by-step instructions to reproduce the issue
- Proof-of-concept or exploit code (if possible)
- Impact of the issue, including how an attacker might exploit it

## Security Practices

### Dependency Scanning

Dependencies are monitored automatically via **GitHub Dependabot** alerts and
PRs, plus **`pnpm audit`** and **`pip-audit`** in
`.github/workflows/security-audit.yml`. Dependabot security updates are enabled
on this repository.

### Static Application Security Testing (SAST) & Container Scanning

Every pull request and push to `master` is analysed in
`.github/workflows/security-scan.yml` with:

- **CodeQL (`github/codeql-action@v4`)** — semantic code analysis for
  JavaScript, TypeScript, and Python
- **Trivy** — filesystem and Docker image (`apps/api`, `apps/web`) vulnerability
  scanning (`ignore-unfixed: true` for actionable patch tracking)

### Penetration Testing

Automated security test suites and adversarial test modules run inside the
repository CI. External third-party penetration testing is **not** scheduled on
a quarterly cadence for this open-source release; reports via Private
Vulnerability Reporting are triaged as they arrive.

### Secrets Scanning

CI runs **Gitleaks** (`.gitleaks.toml`) in both `security-scan.yml` and
`security-audit.yml`, and GitHub Secret Scanning is enabled on the repository.

## Bug Bounty Program

Vaeloom does **not** currently operate a paid bug bounty program. Responsible
disclosures submitted through
**[GitHub Private Vulnerability Reporting](https://github.com/Driftloom/Vaeloom/security/advisories/new)**
are credited in the resulting security advisory (unless you request anonymity).

## Disclosure Policy

- Please allow a **90-day** coordinated disclosure window from the date a fix is
  released before sharing exploit details publicly.
- Confirmed vulnerabilities receive a GitHub Security Advisory on this
  repository once patched.
- Reporters are credited in the advisory unless they request anonymity.
