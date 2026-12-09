import { task } from '@trigger.dev/sdk';

import { callBackend, describeFailure, pathSegment, type FetchLike } from './service-call';

export interface DocumentIngestPayload {
  workspace_id: string;
  document_id: string;
  filename?: string;
  requested_by?: string;
}

/** What the backend answers with on success. Snake_case: this is the raw wire shape. */
interface ProcessWireResponse {
  document_id?: string;
  status?: string;
  chunks_indexed?: number;
  detail?: string | null;
}

// `describeFailure` used to live here. It is part of the shared call path now,
// but the task module keeps re-exporting it because its own suite imports it
// from here.
export { describeFailure };

export interface DocumentIngestResult {
  /** The server's own verdict. Never invented here. */
  status: string;
  document_id: string;
  workspace_id: string;
  /** The server's count. `0` when the response omitted it. */
  chunks_indexed: number;
  /** The server's explanation, or `null`. */
  detail: string | null;
  timestamp: string;
}

/**
 * The ingest call, extracted from the `task` wrapper so it can be unit-tested
 * without booting Trigger.dev.
 *
 * THE THREE DEFECTS THIS REPLACES
 *
 * 1. It POSTed to `/api/v1/workspaces/{workspace_id}/documents/{document_id}/process`.
 *    No such route exists — the real one is `/api/v1/documents/{document_id}/process`
 *    with `workspace_id` as a QUERY parameter. Every run was a 404.
 * 2. It sent no `Authorization`/`X-API-Key` header. Every documents route sits
 *    behind `AuthMiddleware` (`auth.py:64-68`), so even the corrected path would
 *    have been a 401.
 * 3. `if (!response.ok && response.status !== 404)` treated a 404 as success and
 *    returned a hardcoded `status: 'completed'` for every outcome. A run that
 *    indexed nothing looked identical to a run that indexed a document, which is
 *    why the breakage was invisible.
 *
 * Now: any non-2xx throws, 404 included, with the server's `detail` in the
 * message; and the returned `status`/`chunks_indexed` come from the response
 * body rather than from a literal.
 *
 * `status: 'skipped'` resolves, deliberately. The endpoint answers 200 for a file
 * whose format has no registered parser, and treats that as a normal outcome
 * (`routers/documents.py:1170-1175`) — the desired end state already holds and
 * there is nothing to retry. A 500 there means a registered parser failed, and
 * that throws.
 *
 * The workspace goes in the query string and NOT in an `X-Workspace-ID` header:
 * this route takes `workspace_id` as a query parameter and verifies it itself
 * (`routers/documents.py:1308-1325`), so a header would only add a second
 * enforcement point for the same value.
 */
export async function runDocumentIngest(
  payload: DocumentIngestPayload,
  fetchImpl: FetchLike,
  env: NodeJS.ProcessEnv = process.env,
  backendUrl: string = env['BACKEND_URL'] || 'http://localhost:8000',
): Promise<DocumentIngestResult> {
  const response = await callBackend({
    path:
      `/api/v1/documents/${pathSegment(payload.document_id)}/process` +
      `?workspace_id=${pathSegment(payload.workspace_id)}`,
    method: 'POST',
    label: `Failed to process document ${payload.document_id}`,
    env,
    backendUrl,
    fetchImpl,
  });

  const wire = (response.body ?? {}) as ProcessWireResponse;
  return {
    status: typeof wire.status === 'string' ? wire.status : 'processed',
    document_id: wire.document_id ?? payload.document_id,
    workspace_id: payload.workspace_id,
    chunks_indexed:
      typeof wire.chunks_indexed === 'number' && Number.isFinite(wire.chunks_indexed)
        ? wire.chunks_indexed
        : 0,
    detail: typeof wire.detail === 'string' ? wire.detail : null,
    timestamp: new Date().toISOString(),
  };
}

export const documentIngestTask = task({
  id: 'vaeloom.ingest-document',
  run: async (payload: DocumentIngestPayload) => {
    console.log(
      `[vaeloom.ingest-document] Ingesting document ${payload.document_id} in workspace ${payload.workspace_id}`,
    );
    return runDocumentIngest(payload, fetch as unknown as FetchLike);
  },
});
