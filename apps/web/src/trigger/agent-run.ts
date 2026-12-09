import { task } from '@trigger.dev/sdk';

import { callBackend, type FetchLike } from './service-call';

export interface AgentRunPayload {
  workspace_id: string;
  user_id: string; // Mandatory non-null user identity
  agent_id: string;
  message: string;
  session_id?: string;
}

export interface AgentRunResult {
  status: string;
  agent_id: string;
  /** The server's response, verbatim. */
  result: unknown;
  timestamp: string;
}

/**
 * The agent-run call, extracted from the `task` wrapper so it can be unit-tested
 * without booting Trigger.dev.
 *
 * THE DEFECTS THIS REPLACES
 *
 * 1. It sent no credential. `/api/v1/orchestrator/execute` sits behind
 *    `AuthMiddleware` and is not in `PUBLIC_PATHS`, so every call was a 401.
 * 2. It omitted `session_id`, even though `OrchestratorExecuteRequest` declares
 *    it (`routers/orchestrator.py:29-34`). Every multi-turn conversation
 *    restarted from scratch.
 * 3. It sent no `X-Workspace-ID`, so `request.state.workspace_id` was never
 *    populated and the request ran unscoped at the middleware layer.
 * 4. Its failure message was the bare `response.statusText`. The case an
 *    operator most needs to see is a 403 `User ID mismatch with authenticated
 *    identity` — the service key belongs to a different identity than the
 *    `user_id` in the payload — and that reason was invisible.
 *
 * The `user_id` in the body is still the caller's to state: the route compares
 * it against the identity the credential resolved to and answers 403 on a
 * mismatch (`routers/orchestrator.py:51-58`). The credential does not bypass
 * that check.
 */
export async function runAgentRun(
  payload: AgentRunPayload,
  fetchImpl: FetchLike,
  env: NodeJS.ProcessEnv = process.env,
  backendUrl: string = env['BACKEND_URL'] || 'http://localhost:8000',
): Promise<AgentRunResult> {
  // `session_id` is omitted entirely when there is none, so the body is exactly
  // the DTO the route declares.
  const body: Record<string, unknown> = {
    workspace_id: payload.workspace_id,
    user_id: payload.user_id,
    agent_id: payload.agent_id,
    message: payload.message,
  };
  if (payload.session_id) {
    body['session_id'] = payload.session_id;
  }

  const response = await callBackend({
    path: '/api/v1/orchestrator/execute',
    method: 'POST',
    body,
    workspaceHeader: payload.workspace_id,
    label: `Failed to run agent ${payload.agent_id}`,
    env,
    backendUrl,
    fetchImpl,
  });

  return {
    status: 'success',
    agent_id: payload.agent_id,
    result: response.body,
    timestamp: new Date().toISOString(),
  };
}

export const agentRunTask = task({
  id: 'vaeloom.run-agent',
  run: async (payload: AgentRunPayload) => {
    console.log(
      `[vaeloom.run-agent] Starting agent run for ${payload.agent_id} in workspace ${payload.workspace_id}`,
    );
    return runAgentRun(payload, fetch as unknown as FetchLike);
  },
});
