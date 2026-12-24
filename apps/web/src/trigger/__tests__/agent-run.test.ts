/**
 * `@trigger.dev/sdk` ships ESM-only and the app's Jest config does not transform
 * it, so importing the real module fails at parse time on `nanoid` before a single
 * assertion runs. `task()` is only a registry call — the behaviour under test is
 * `runAgentRun`, which the task delegates to verbatim — so stubbing the factory is
 * enough to get the module graph loaded.
 */
jest.mock('@trigger.dev/sdk', () => ({
  task: (definition: { id: string; run: unknown }) => definition,
}));

import { runAgentRun, type AgentRunPayload } from '../agent-run';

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

const PAYLOAD: AgentRunPayload = {
  workspace_id: 'ws-abc',
  user_id: 'user-123',
  agent_id: 'ats-agent',
  message: 'score my resume',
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

describe('runAgentRun — the credential it sends', () => {
  it('sends the service key as X-API-Key, the header the auth middleware reads', async () => {
    const { fetchImpl, calls } = respondWith({ response: 'ok' }, { status: 200 });

    await runAgentRun(PAYLOAD, fetchImpl, ENV);

    // Without this the call is a 401: `/api/v1/orchestrator/execute` sits behind
    // AuthMiddleware and is not in PUBLIC_PATHS.
    expect(calls[0].init?.headers?.['X-API-Key']).toBe(GOOD_KEY);
  });

  it('refuses to call the API at all when no usable key is configured', async () => {
    const { fetchImpl, calls } = respondWith({}, { status: 200 });

    await expect(
      runAgentRun(PAYLOAD, fetchImpl, { BACKEND_URL: 'https://api.example.test' }),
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
      runAgentRun(PAYLOAD, fetchImpl, {
        BACKEND_URL: 'https://api.example.test',
        VAELOOM_SERVICE_API_KEY: value,
      }),
    ).rejects.toThrow(/no usable service credential/);
    expect(calls).toHaveLength(0);
  });
});

describe('runAgentRun — the request it makes', () => {
  it('POSTs to /api/v1/orchestrator/execute with the DTO the route declares', async () => {
    const { fetchImpl, calls } = respondWith({ response: 'ok' }, { status: 200 });

    await runAgentRun(PAYLOAD, fetchImpl, ENV);

    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe('https://api.example.test/api/v1/orchestrator/execute');
    expect(calls[0].init?.method).toBe('POST');
    expect(JSON.parse(calls[0].init?.body ?? '{}')).toEqual({
      workspace_id: 'ws-abc',
      user_id: 'user-123',
      agent_id: 'ats-agent',
      message: 'score my resume',
    });
  });

  it('forwards session_id, which the previous version silently dropped', async () => {
    const { fetchImpl, calls } = respondWith({ response: 'ok' }, { status: 200 });

    await runAgentRun({ ...PAYLOAD, session_id: 'sess-9' }, fetchImpl, ENV);

    // `OrchestratorExecuteRequest.session_id` exists; the old body omitted it, so
    // every multi-turn conversation restarted from scratch.
    expect(JSON.parse(calls[0].init?.body ?? '{}')).toMatchObject({ session_id: 'sess-9' });
  });

  it('scopes the request with X-Workspace-ID', async () => {
    const { fetchImpl, calls } = respondWith({ response: 'ok' }, { status: 200 });

    await runAgentRun(PAYLOAD, fetchImpl, ENV);

    expect(calls[0].init?.headers?.['X-Workspace-ID']).toBe('ws-abc');
  });
});

describe('runAgentRun — a failure is a failure', () => {
  it('throws on 403 and quotes the server detail', async () => {
    const { fetchImpl } = respondWith(
      { detail: 'User ID mismatch with authenticated identity' },
      { ok: false, status: 403, statusText: 'Forbidden' },
    );

    // This is the case an operator has to diagnose: the service key belongs to a
    // different identity than `payload.user_id`, and the route rejects the pair.
    await expect(runAgentRun(PAYLOAD, fetchImpl, ENV)).rejects.toThrow(
      /User ID mismatch with authenticated identity/,
    );
  });

  it('surfaces the server detail for a 401', async () => {
    const { fetchImpl } = respondWith(
      { detail: 'Invalid or expired API key' },
      { ok: false, status: 401, statusText: 'Unauthorized' },
    );

    await expect(runAgentRun(PAYLOAD, fetchImpl, ENV)).rejects.toThrow(
      /Invalid or expired API key/,
    );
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

    await expect(runAgentRun(PAYLOAD, fetchImpl, ENV)).rejects.toThrow(
      /HTTP 502 Bad Gateway\): Bad Gateway/,
    );
  });
});

describe('runAgentRun — what it returns', () => {
  it('returns the server response as the result', async () => {
    const { fetchImpl } = respondWith({ response: 'scored', score: 0.8 }, { status: 200 });

    const result = await runAgentRun(PAYLOAD, fetchImpl, ENV);

    expect(result.status).toBe('success');
    expect(result.agent_id).toBe('ats-agent');
    expect(result.result).toEqual({ response: 'scored', score: 0.8 });
  });

  it('carries an ISO timestamp so a run is traceable in the Trigger log', async () => {
    const { fetchImpl } = respondWith({ response: 'ok' }, { status: 200 });

    const result = await runAgentRun(PAYLOAD, fetchImpl, ENV);

    expect(new Date(result.timestamp).toISOString()).toBe(result.timestamp);
  });
});
