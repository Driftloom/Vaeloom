/**
 * The one place a Trigger task talks to the Vaeloom backend.
 *
 * WHY THIS EXISTS
 *
 * Three tasks each hand-rolled their own `fetch`. One of them carried a
 * credential; the other two did not, so both made unauthenticated calls that
 * came back 401 — and because they only checked `response.ok` and then returned
 * a hardcoded status, both reported success anyway. No per-task test could see
 * that, because each suite only ever asserted its own behaviour.
 *
 * So the credential, the workspace scoping header, the path encoding and the
 * error-body parsing all live here, and every task goes through `callBackend`.
 * A task that hand-rolls its own fetch can no longer silently omit the key.
 *
 * WHAT THE CREDENTIAL IS
 *
 * `getToken()` (`lib/api.ts:197`) reads a browser session, which does not exist
 * in a Trigger worker. The repo's existing service-to-service mechanism is the
 * API key the auth middleware already accepts: `X-API-Key: vael_<...>`, or
 * `Authorization: Bearer vael_<...>` (`apps/api/src/api/middleware/auth.py:84`,
 * `:92-97` shape gate, `:100-142` lookup). The middleware resolves it to a user
 * id and tenant before the route runs, so the route's own workspace checks still
 * apply — the key is a credential, not a bypass.
 *
 * THE KEY NEEDS A WRITE-CAPABLE IDENTITY
 *
 * The routes these tasks call are gated on write roles and on
 * `required_permission="write"`, so a key belonging to a viewer-role member
 * gets a 403, not a 200 with zero work done. Nothing in a task can detect that
 * ahead of the call; the 403's `detail` is what makes it diagnosable.
 *
 * `VAELOOM_SERVICE_API_KEY` is the canonical name; `BACKEND_API_KEY` is accepted
 * as an alias because the web app already namespaces backend-facing variables
 * that way (`BACKEND_URL`).
 */

/** The subset of `Response` this module reads. Keeps the unit tests free of globals. */
export type FetchLike = (
  input: string,
  init?: { method?: string; headers?: Record<string, string>; body?: string },
) => Promise<{
  ok: boolean;
  status: number;
  statusText: string;
  json: () => Promise<unknown>;
}>;

/**
 * The service credential, resolved from the environment.
 *
 * Returns `null` when there is nothing usable, so the caller can refuse to
 * spend a request. The middleware rejects anything that is not `vael_`-prefixed
 * and at least 20 characters (`auth.py:92-97`), so failing here is a better
 * error than a 401.
 */
export function serviceApiKey(env: NodeJS.ProcessEnv = process.env): string | null {
  const raw = env['VAELOOM_SERVICE_API_KEY'] ?? env['BACKEND_API_KEY'];
  if (typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (!trimmed.startsWith('vael_') || trimmed.length < 20) return null;
  return trimmed;
}

/**
 * Pull the human-readable reason out of a FastAPI error body.
 *
 * FastAPI's `HTTPException` bodies are `{"detail": "..."}` or, for validation
 * errors, `{"detail": [{...}]}`. Both are handled; anything else falls back to
 * the status line so the thrown message is never empty.
 */
export function describeFailure(body: unknown, status: number, statusText: string): string {
  if (body && typeof body === 'object') {
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === 'string' && detail.trim()) return detail.trim();
    if (Array.isArray(detail) && detail.length > 0) return JSON.stringify(detail);
    const message = (body as { message?: unknown }).message;
    if (typeof message === 'string' && message.trim()) return message.trim();
  }
  return statusText || `HTTP ${status}`;
}

/**
 * Encode one path segment.
 *
 * Callers build their path from user- and database-supplied ids, so every
 * segment goes through here. Interpolating a raw id would let a value such as
 * `a b/../c` reshape the path.
 */
export function pathSegment(value: string): string {
  return encodeURIComponent(value);
}

export interface BackendCall {
  /**
   * The path, beginning with `/`, including any query string. Segments must
   * already be encoded with `pathSegment`.
   */
  path: string;
  /** Defaults to `POST`. */
  method?: string;
  /**
   * JSON body. Omit it entirely for routes that declare no body model — an
   * empty JSON body would be read as a malformed request, not as "no body".
   */
  body?: unknown;
  /**
   * Sent as `X-Workspace-ID`.
   *
   * Only routes that read the workspace from `request.state.workspace_id` need
   * this — `get_workspace_id` (`api/dependencies.py:45`) is populated by
   * `TenantMiddleware` from that header, never from a JSON body. Routes that
   * take the workspace as a query parameter (or that verify it themselves)
   * should leave this unset: the value would be the same, but it would engage a
   * second enforcement point for no gain.
   */
  workspaceHeader?: string;
  /**
   * The human-readable prefix of the thrown error, e.g.
   * `Failed to sync connector conn-123`.
   */
  label: string;
  env?: NodeJS.ProcessEnv;
  backendUrl?: string;
  fetchImpl: FetchLike;
}

export interface BackendResponse {
  status: number;
  statusText: string;
  /** The parsed JSON body, or `null` when the response had no JSON body. */
  body: unknown;
}

/**
 * Call the Vaeloom backend with the service credential attached.
 *
 * Throws — never returns a falsy result — on any non-2xx response, with the
 * server's own `detail` in the message. A task that resolves has a 2xx in
 * hand; a task that throws has the reason.
 */
export async function callBackend(call: BackendCall): Promise<BackendResponse> {
  const env = call.env ?? process.env;
  const apiKey = serviceApiKey(env);
  if (!apiKey) {
    throw new Error(
      `${call.label}: no usable service credential. Set VAELOOM_SERVICE_API_KEY ` +
        '(or BACKEND_API_KEY) to an enabled API key of the form vael_<32+ chars>. Refusing to ' +
        'call the API unauthenticated — the request would 401, and a task that does not check the ' +
        'response reports success anyway.',
    );
  }

  const backendUrl = call.backendUrl ?? env['BACKEND_URL'] ?? 'http://localhost:8000';
  const url = `${backendUrl.replace(/\/+$/, '')}${call.path}`;

  const headers: Record<string, string> = { 'X-API-Key': apiKey };
  if (call.workspaceHeader) {
    headers['X-Workspace-ID'] = call.workspaceHeader;
  }

  const init: { method: string; headers: Record<string, string>; body?: string } = {
    method: call.method ?? 'POST',
    headers,
  };
  if (call.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(call.body);
  }

  const response = await call.fetchImpl(url, init);

  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    // A 204, an empty body or an HTML error page from a proxy. Leave `body`
    // null and let the branch below describe the failure from the status.
    body = null;
  }

  if (!response.ok) {
    throw new Error(
      `${call.label} (HTTP ${response.status} ${response.statusText}): ` +
        describeFailure(body, response.status, response.statusText),
    );
  }

  return { status: response.status, statusText: response.statusText, body };
}
