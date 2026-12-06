#!/usr/bin/env node
/**
 * Generate the TypeScript SDK's wire types from the committed OpenAPI spec.
 *
 * The SDK used to hand-maintain camelCase interfaces while the API serialises
 * snake_case over the wire (`transformKeys` in apps/web is a *client-side*
 * convenience; a direct API consumer never sees it). That mismatch is how
 * `MemoryQuery.limit` and `filters` came to be silently ignored. Types are now
 * derived from `specs/api/openapi.yaml`, which `scripts/gen_openapi.py`
 * generates from the FastAPI app, so the SDK cannot drift from the contract
 * without this check failing.
 *
 * Usage:
 *   node scripts/gen-sdk-types.mjs           # write the committed artefact
 *   node scripts/gen-sdk-types.mjs --check   # fail if the artefact is stale
 */
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

import openapiTS, { astToString } from 'openapi-typescript';

const ROOT = new URL('../', import.meta.url);
const INPUT = new URL('specs/api/openapi.yaml', ROOT);
const OUTPUT = new URL('sdk/typescript/src/generated/openapi.d.ts', ROOT);
const CHECK = process.argv.includes('--check');

const HEADER = `/**
 * GENERATED FILE — do not edit.
 *
 * Source: specs/api/openapi.yaml (regenerate with \`pnpm gen:openapi\`)
 * Generator: \`pnpm gen:sdk-types\` (scripts/gen-sdk-types.mjs)
 *
 * Field names are the wire format: snake_case. Response casing is not
 * transformed by the API; only the Next.js web client camelCases locally.
 */
`;

const ast = await openapiTS(INPUT, {
  // Pydantic defaults are filled by the server; a request type should not force
  // the caller to repeat `top_k: 10` just because the schema documents it.
  defaultNonNullable: false,
});
const rendered = HEADER + astToString(ast);

if (CHECK) {
  let committed = '';
  try {
    committed = await readFile(OUTPUT, 'utf8');
  } catch {
    console.error(`Missing generated SDK types: ${fileURLToPath(OUTPUT)}`);
    process.exit(1);
  }
  if (committed !== rendered) {
    console.error(
      'Generated SDK types are stale. Run `pnpm gen:sdk-types` and commit the result.',
    );
    process.exit(1);
  }
  console.log('SDK types are in sync with specs/api/openapi.yaml.');
} else {
  await mkdir(new URL('sdk/typescript/src/generated/', ROOT), { recursive: true });
  await writeFile(OUTPUT, rendered, 'utf8');
  console.log(`Generated ${fileURLToPath(OUTPUT)}`);
}
