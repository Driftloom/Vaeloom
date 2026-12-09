/**
 * `@trigger.dev/sdk` ships ESM-only and the app's Jest config does not transform
 * it, so importing the real module fails at parse time on `nanoid` before a single
 * assertion runs. `task()` is only a registry call — the behaviour under test is
 * `runConnectorSync`, which the task delegates to verbatim — so stubbing the
 * factory is enough to get the module graph loaded.
 */
jest.mock('@trigger.dev/sdk', () => ({
  task: (definition: { id: string; run: unknown }) => definition,
}));

import { runConnectorSync, type ConnectorSyncPayload } from '../connector-sync';

type FetchStub = (
  input: string,
  init?: { method?: string; headers?: Record<string, string>; body?: string },
) => Promise<{
  ok: boolean;
  status: number;
  statusText: string;
  json: () => Promise<unknown>;
}>;

const GOOD_KEY = `vael_${'a'.repeat(40)}`;
const ENV = { BACKEND_URL: 'https://api.example.test', VAELOOM_SERVICE_API_KEY: GOOD_KEY };

const PAYLOAD: ConnectorSyncPayload = {
  workspace_id: 'ws-abc',
  connector_id: 'conn-123',
  provider: 'gmail',
};

function respondWith(
  body: unknown,
  response: { ok?: boolean; status?: number; statusText?: string },
) {
  const status = response.status ?? 200;
  const calls: { url: string; init: Parameters<FetchStub>[1] }[] = [];
  const fetchImpl: FetchStub = async (url, init) => {
    calls.push({ url, init });
    return {
      ok: response.ok ?? (status >= 200 && status < 300),
      status,
      statusText: response.statusText ?? 'OK',
      json: async () => body,
    };
  };
  return { fetchImpl, calls };
}

describe('runConnectorSync — the credential it sends', () => {
  it('sends the service key as X-API-Key, the header the auth middleware reads', async () => {
    const { fetchImpl, calls } = respondWith({ status: 'syncing' }, { status: 200 });

    await runConnectorSync(PAYLOAD, fetchImpl, ENV);

    // Without this the call is a 401: `/api/v1/connectors/*` sits behind
    // AuthMiddleware and no connectors route is in PUBLIC_PATHS.
    expect(calls[0].init?.headers?.['X-API-Key']).toBe(GOOD_KEY);
  });

  it('refuses to call the API at all when no usable key is configured', async () => {
    const { fetchImpl, calls } = respondWith({}, { status: 200 });

    await expect(
      runConnectorSync(PAYLOAD, fetchImpl, { BACKEND_URL: 'https://api.example.test' }),
    ).rejects.toThrow(/VAELOOM_SERVICE_API_KEY/);
    expect(calls).toHaveLength(0);
  });

  it.each([
    ['wrong prefix', `secret_${'a'.repeat(40)}`],
    ['too short to be a real key', 'vael_short'],
    ['blank', '   '],
  ])('rejects a key that is %s before spending a request', async (_label, value) => {
    const { fetchImpl, calls } = respondWith({}, { status: 200 });

    await expect(
      runConnectorSync(PAYLOAD, fetchImpl, {
        BACKEND_URL: 'https://api.example.test',
        VAELOOM_SERVICE_API_KEY: value,
      }),
    ).rejects.toThrow(/no usable service credential/);
    expect(calls).toHaveLength(0);
  });
});

describe('runConnectorSync — the request it makes', () => {
  it('POSTs to /api/v1/connectors/{id}/sync', async () => {
    const { fetchImpl, calls } = respondWith({ status: 'syncing' }, { status: 200 });

    await runConnectorSync(PAYLOAD, fetchImpl, ENV);

    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe('https://api.example.test/api/v1/connectors/conn-123/sync');
    expect(calls[0].init?.method).toBe('POST');
  });

  it('encodes the connector id, so a hostile id cannot escape the path', async () => {
    const { fetchImpl, calls } = respondWith({ status: 'syncing' }, { status: 200 });

    await runConnectorSync({ ...PAYLOAD, connector_id: 'a b/../c' }, fetchImpl, ENV);

    expect(calls[0].url).toBe('https://api.example.test/api/v1/connectors/a%20b%2F..%2Fc/sync');
  });

  it('scopes the request with X-Workspace-ID, because the route reads the workspace from request state', async () => {
    const { fetchImpl, calls } = respondWith({ status: 'syncing' }, { status: 200 });

    await runConnectorSync(PAYLOAD, fetchImpl, ENV);

    // `get_workspace_id` reads `request.state.workspace_id`, which TenantMiddleware
    // populates from this header — NOT from a JSON body. The previous version sent
    // `workspace_id` in the body, where the route ignores it, so the request ran
    // unscoped.
    expect(calls[0].init?.headers?.['X-Workspace-ID']).toBe('ws-abc');
  });

  it('tolerates a trailing slash on BACKEND_URL', async () => {
    const { fetchImpl, calls } = respondWith({ status: 'syncing' }, { status: 200 });

    await runConnectorSync(PAYLOAD, fetchImpl, {
      ...ENV,
      BACKEND_URL: 'https://api.example.test/',
    });

    expect(calls[0].url).toBe('https://api.example.test/api/v1/connectors/conn-123/sync');
  });
});

describe('runConnectorSync — the connector id it accepts', () => {
  it('accepts the event-fan-out envelope, where the id lives under payload', async () => {
    // `event_service.dispatch_event_workflow` sends
    // {event_id, event_type, workspace_id, payload} — and it maps
    // "connector.updated" to this task.
    const { fetchImpl, calls } = respondWith({ status: 'syncing' }, { status: 200 });

    await runConnectorSync(
      {
        workspace_id: 'ws-abc',
        payload: { connector_id: 'conn-456', provider: 'gmail' },
      },
      fetchImpl,
      ENV,
    );

    expect(calls[0].url).toBe('https://api.example.test/api/v1/connectors/conn-456/sync');
  });

  it('refuses to build a URL from a missing connector id', async () => {
    const { fetchImpl, calls } = respondWith({}, { status: 200 });

    // The previous version interpolated `undefined` into the path and called
    // /api/v1/connectors/undefined/sync.
    await expect(runConnectorSync({ workspace_id: 'ws-abc' }, fetchImpl, ENV)).rejects.toThrow(
      /connector_id is required/,
    );
    expect(calls).toHaveLength(0);
  });
});

describe('runConnectorSync — a failure is a failure', () => {
  it('throws on 401 instead of reporting a sync', async () => {
    const { fetchImpl } = respondWith(
      { detail: 'Not authenticated' },
      { ok: false, status: 401, statusText: 'Unauthorized' },
    );

    await expect(runConnectorSync(PAYLOAD, fetchImpl, ENV)).rejects.toThrow(
      /Failed to sync connector conn-123 \(HTTP 401/,
    );
  });

  it('surfaces the server detail in the thrown message', async () => {
    const { fetchImpl } = respondWith(
      { detail: 'Connector not found' },
      { ok: false, status: 404, statusText: 'Not Found' },
    );

    await expect(runConnectorSync(PAYLOAD, fetchImpl, ENV)).rejects.toThrow(/Connector not found/);
  });

  it('still throws when the error body is not JSON', async () => {
    const fetchImpl: FetchStub = async () => ({
      ok: false,
      status: 502,
      statusText: 'Bad Gateway',
      json: async () => {
        throw new SyntaxError('Unexpected token < in JSON');
      },
    });

    await expect(runConnectorSync(PAYLOAD, fetchImpl, ENV)).rejects.toThrow(
      /HTTP 502 Bad Gateway\): Bad Gateway/,
    );
  });
});

describe('runConnectorSync — what it returns', () => {
  it('reports the server status instead of a hardcoded one', async () => {
    const { fetchImpl } = respondWith({ status: 'deferred' }, { status: 200 });

    const result = await runConnectorSync(PAYLOAD, fetchImpl, ENV);

    expect(result.status).toBe('deferred');
    expect(result.connector_id).toBe('conn-123');
  });

  it('carries an ISO timestamp so a run is traceable in the Trigger log', async () => {
    const { fetchImpl } = respondWith({ status: 'syncing' }, { status: 200 });

    const result = await runConnectorSync(PAYLOAD, fetchImpl, ENV);

    expect(new Date(result.timestamp).toISOString()).toBe(result.timestamp);
  });
});
