# API Reference

> **Purpose:** Central index for Vaeloom API documentation, SDK references, and
> integration guides **Status:** ✅ Published **Owner:** Platform Team
> **Version:** 2.0 **Last Updated:** 2026-07-17

## Overview

Vaeloom exposes a comprehensive REST API for programmatic access to memory,
agents, knowledge graph, and workspace functionality. The API is versioned,
authenticated, and follows RESTful conventions.

## API Documentation

| Document                                  | Description                         |
| ----------------------------------------- | ----------------------------------- |
| [API Architecture](./API-Architecture.md) | API design principles and patterns  |
| [API Reference](../API_REFERENCE.md)      | Complete API endpoint reference     |
| [API Versioning](./API-Versioning.md)     | Versioning strategy and lifecycle   |
| [REST Standards](../../specs/api/REST-Standards.md) | REST conventions and best practices |
| [GraphQL](./GraphQL.md)                   | GraphQL integration details         |
| [Authentication](./Authentication.md)     | Auth patterns and token management  |
| [Rate Limiting](./Rate-Limiting.md)       | Rate limit policies                 |

## SDKs

| SDK                                    | Language     | Status    | Package        |
| -------------------------------------- | ------------ | --------- | -------------- |
| [TypeScript SDK](../../sdk/typescript) | TypeScript   | ✅ Alpha  | `@vaeloom/sdk` |
| [Python SDK](../../sdk/python)         | Python 3.12+ | ✅ Alpha  | `vaeloom-sdk`  |
| [OpenAPI spec](../../specs/api/openapi.yaml) | HTTP   | ✅ Stable | N/A            |

## Quick Start

```typescript
import { VaeloomClient } from '@vaeloom/sdk';

const client = new VaeloomClient({ apiKey: 'your-api-key' });
const status = await client.healthCheck(); // "ok"
```

## OpenAPI Sync (keep the spec + reference current)

`specs/api/openapi.yaml` is generated from code by `scripts/gen_openapi.py`,
which imports `apps/api/src/api/main.py` offline with mock env vars. The
generator forces `ENTERPRISE_ROUTES_ENABLED=1`, so the committed artefact
describes the full enterprise surface: **352 paths / 439 operations**. The
default process (flag off) mounts **296** of those paths. After any router
change:

```bash
pnpm gen:openapi          # from repo root
pnpm check:sdk-types      # regenerate/verify the TypeScript SDK types
```

The generator asserts that the enterprise routers are present, so a silent
regression to the default surface fails the build rather than shrinking the
spec. Excluded by design: none — the 10 enterprise-gated routers (billing,
plugins, analytics, audit, iam, recommendations, webhooks, admin_console, scim,
feature_flags) are part of the committed enterprise surface. Local-dev
companion: [Local-Development.md](./Local-Development.md) and
[Local enterprise profile](../enterprise/Local-Enterprise-Profile.md).

> _Last verified: 2026-12-05._

## Related Documents

- [SDK Documentation](../SDK-Documentation.md)
- [Integration Guide](../Integration-Guide.md)
- [Backend Architecture](./Backend-Architecture.md)
