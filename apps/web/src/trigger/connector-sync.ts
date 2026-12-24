import { task } from '@trigger.dev/sdk';

import { callBackend, pathSegment, type FetchLike } from './service-call';

export interface ConnectorSyncPayload {
  workspace_id: string;
  connector_id?: string;
  provider?: string;
  /**
   * The event-fan-out envelope nests the real payload under `payload`.
   *
   * `EventService.dispatch_event_workflow` sends
   * `{event_id, event_type, workspace_id, payload}` and maps
   * `connector.updated` to this task (`services/event_service.py:51-66`), so
   * this is the shape the task actually receives in production.
   */
  payload?: {
    connector_id?: string;
    provider?: string;
  };
}

/** What the backend answers with on success. Snake_case: this is the raw wire shape. */
interface SyncWireResponse {
  connector_id?: string;
  status?: string;
  error?: string | null;
}

export interface ConnectorSyncResult {
  /** The server's own verdict. Never invented here. */
  status: string;
  connector_id: string;
  workspace_id: string;
  /** The server's error text, or `null`. */
  error: string | null;
  timestamp: string;
}

/**
 * The connector sync call, extracted from the `task` wrapper so it can be
 * unit-tested without booting Trigger.dev.
 *
 * THE DEFECTS THIS REPLACES
 *
 * 1. It sent no credential. `/api/v1/connectors/*` sits behind `AuthMiddleware`
 *    and no connectors route is in `PUBLIC_PATHS`, so every call was a 401.
 * 2. It put `workspace_id` in the JSON body. The route declares no body model,
 *    so the body was discarded, and the route reads the workspace from
 *    `request.state.workspace_id` (`get_workspace_id`,
 *    `api/dependencies.py:45`), which `TenantMiddleware` populates from the
 *    `X-Workspace-ID` header. The request therefore ran unscoped.
 * 3. It interpolated `payload.connector_id` straight into the path, so a
 *    missing id produced a request to `/api/v1/connectors/undefined/sync`.
 * 4. Its failure message was the bare `response.statusText`, which does not say
 *    which connector failed or why.
 */
export async function runConnectorSync(
  payload: ConnectorSyncPayload,
  fetchImpl: FetchLike,
  env: NodeJS.ProcessEnv = process.env,
  backendUrl: string = env['BACKEND_URL'] || 'http://localhost:8000',
): Promise<ConnectorSyncResult> {
  const connectorId = payload.connector_id ?? payload.payload?.connector_id;
  if (!connectorId) {
    throw new Error(
      'Failed to sync connector: connector_id is required. The task received neither ' +
        '`connector_id` nor `payload.connector_id`, so there is nothing to sync.',
    );
  }

  const response = await callBackend({
    path: `/api/v1/connectors/${pathSegment(connectorId)}/sync`,
    method: 'POST',
    // The route reads the workspace from request state, so the header is the only
    // way to scope it (`routers/connectors.py:570-582`).
    workspaceHeader: payload.workspace_id,
    label: `Failed to sync connector ${connectorId}`,
    env,
    backendUrl,
    fetchImpl,
  });

  const wire = (response.body ?? {}) as SyncWireResponse;
  return {
    // `SyncStatusResponse.status` is always present; `unknown` says "the server
    // did not say" rather than inventing a state.
    status: typeof wire.status === 'string' ? wire.status : 'unknown',
    connector_id: typeof wire.connector_id === 'string' ? wire.connector_id : connectorId,
    workspace_id: payload.workspace_id,
    error: typeof wire.error === 'string' ? wire.error : null,
    timestamp: new Date().toISOString(),
  };
}

export const connectorSyncTask = task({
  id: 'vaeloom.sync-connector',
  run: async (payload: ConnectorSyncPayload) => {
    const connectorId = payload.connector_id ?? payload.payload?.connector_id ?? '(unknown)';
    const provider = payload.provider ?? payload.payload?.provider ?? '(unknown)';
    console.log(`[vaeloom.sync-connector] Syncing connector ${connectorId} (${provider})`);
    return runConnectorSync(payload, fetch as unknown as FetchLike);
  },
});
