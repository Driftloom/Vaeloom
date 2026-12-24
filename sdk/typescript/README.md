# @vaeloom/sdk

> **Status: unsupported / workspace-only.** This package is `private` and is
> **not published to npm**. It exists to exercise the public REST surface from
> TypeScript and may change without notice. The supported integration path is
> the HTTP API and `specs/api/openapi.yaml`.

Axios-backed `VaeloomClient` with typed helpers for memory CRUD, agent
listing/execution, health checks, and a raw `request()` escape hatch. Wire types
are generated from the committed OpenAPI spec; do not hand-edit them.

## Usage (from this monorepo)

```typescript
import { VaeloomClient, VaeloomApiError } from '@vaeloom/sdk';

const client = new VaeloomClient({ apiKey: process.env.VAELOOM_API_KEY });

const memory = await client.createMemory({ type: 'note', title: 'Q4 notes' });
const hits = await client.searchMemories({ query: 'Q4', top_k: 5 });
const page = await client.listAgents({ page: 1, page_size: 20 });
```

The default `baseUrl` is `http://localhost:8000` (local API; no hosted API
deployment is included in this repository). Override it with
`new VaeloomClient({ baseUrl: 'https://your-deployment', apiKey: ... })`.

### Casing

The API serialises **snake_case**. The Next.js web client camelCases responses
locally through `transformKeys`; a direct API consumer never sees that
transform. SDK types therefore use `snake_case` (`created_at`, `top_k`,
`page_size`), and request bodies keep the same names.

### Tenant header

`tenantId` sets `X-Tenant-ID`, but it is advisory. The API resolves the tenant
from the authenticated credential and logs/ignores a mismatching header.

## API

- Memory: `createMemory(data)`, `getMemory(id)`,
  `searchMemories({ query, top_k?, threshold?, strategy?, ... })`,
  `deleteMemory(id)`
- Agents: `listAgents(params?)`, `executeAgent(agentId, input)`,
  `getAgentStatus(agentId)`
- Infra: `healthCheck()`, `request(config)` (axios passthrough)
- Errors: every HTTP failure throws `VaeloomApiError` carrying `status`, `code`,
  `requestId`, `docsUrl`, and the raw `body` from the A0.2 envelope.
- Types: `Memory`, `MemoryCreateRequest`, `MemorySearchRequest`,
  `MemorySearchResult`, `Agent`, `AgentExecution`, `AgentListResponse`, plus the
  raw `paths` / `operations` / `components` from the generated spec.

`searchMemories` returns a bare `MemorySearchResult[]` (`{ memory, score }`).
There is no pagination envelope on that endpoint; the old `limit`/`minScore`
names were never read by the API.

## Regenerating types

```bash
pnpm gen:openapi      # FastAPI -> specs/api/openapi.yaml
pnpm gen:sdk-types    # spec -> sdk/typescript/src/generated/openapi.d.ts
pnpm check:sdk-types  # CI guard: fails when the committed types are stale
```

The generated file is excluded from Prettier/ESLint so it stays byte-identical
to the generator output.
