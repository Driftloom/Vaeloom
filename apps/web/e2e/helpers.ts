import { expect, type Locator, type Page, type Response } from '@playwright/test';

// Defaults match e2e/api-launcher.py. Override both sides together for a
// shared environment; the launcher reads the same TEST_* variables.
// Rule shared with e2e/api-launcher.py and scripts/seed.py: use the default
// only when the variable is unset; fail fast if it is set but blank, so a
// blank CI secret cannot silently authenticate with a published password.
function envRequiredNonblank(name: string, fallback: string): string {
  const raw = process.env[name];
  if (raw === undefined) return fallback;
  if (!raw.trim()) {
    throw new Error(`${name} is set but blank; unset it or provide a value.`);
  }
  return raw;
}

export const TEST_USER = {
  email: envRequiredNonblank('TEST_EMAIL', 'audit@vaeloom.test').trim().toLowerCase(),
  password: envRequiredNonblank('TEST_PASSWORD', 'AuditPass123!'),
};

/**
 * A second, independently seeded account (see e2e/api-launcher.py E2E_USERS).
 * Identity-binding tests (an invitation is only honoured for the account it was
 * issued to) need a real, distinct authenticated principal — a second request
 * from the same session is not a cross-account probe.
 */
export const SECOND_USER = {
  email: envRequiredNonblank('DEMO_EMAIL', 'demo@vaeloom.app').trim().toLowerCase(),
  password: envRequiredNonblank('DEMO_PASSWORD', 'demo1234'),
};

/**
 * A principal that stays in its own tenant (see E2E_USERS in
 * e2e/api-launcher.py). Organization authorization has a documented
 * workspace-admin fallback scoped to the organization's tenant, so a
 * same-tenant non-member who owns a workspace is an org admin by design. The
 * only caller the tenant boundary can refuse is one from another tenant, which
 * is what the cross-tenant denial assertions need.
 */
export const OUTSIDER_USER = {
  email: envRequiredNonblank('OUTSIDER_EMAIL', 'outsider@vaeloom.test').trim().toLowerCase(),
  password: envRequiredNonblank('OUTSIDER_PASSWORD', 'OutsiderPass123!'),
};

/**
 * Dedicated principal for the onboarding wizard specs (see E2E_USERS in
 * e2e/api-launcher.py). The wizard is destructive: `reset` wipes the
 * enrollment, and an unfinished enrollment wins over the workspace on the next
 * login. Sharing TEST_USER meant one failed step sent every later spec to
 * /onboarding.
 */
export const ONBOARDING_USER = {
  email: envRequiredNonblank('ONBOARDING_EMAIL', 'onboarding@vaeloom.test').trim().toLowerCase(),
  password: envRequiredNonblank('ONBOARDING_PASSWORD', 'OnboardPass123!'),
};

async function fillLoginForm(page: Page, user: { email: string; password: string }): Promise<void> {
  await page.goto('/login', { waitUntil: 'domcontentloaded' });
  // Wait for React hydration signal so event listeners are active
  await page
    .locator('form[data-hydrated="true"]')
    .waitFor({ state: 'attached', timeout: 30_000 })
    .catch(() => {});
  const emailInput = page.locator('#email');
  await emailInput.waitFor({ state: 'visible', timeout: 30_000 });
  await page.waitForTimeout(300);
  await page.fill('#email', user.email);
  await page.fill('#password', user.password);
  const currentEmail = await emailInput.inputValue();
  if (currentEmail !== user.email) {
    await page.fill('#email', user.email);
    await page.fill('#password', user.password);
  }
}

async function submitLogin(
  page: Page,
  waitFor: string | RegExp | ((url: URL) => boolean),
): Promise<void> {
  await Promise.all([
    page.waitForURL(waitFor, { timeout: 45_000 }),
    page.click('button[type="submit"]'),
  ]);
}

/** UI login against the real backend; resolves to the workspace id. */
export async function login(
  page: Page,
  user: { email: string; password: string } = TEST_USER,
): Promise<string> {
  await fillLoginForm(page, user);
  await submitLogin(page, /\/workspace\/[^/]+/);
  const m = page.url().match(/\/workspace\/([^/?]+)/);
  const wsId = m?.[1];
  if (!wsId) throw new Error('login did not land in a workspace');
  return wsId;
}

/**
 * UI login that accepts any post-auth destination.
 *
 * A fresh enrollment lands on /onboarding; a grandfathered account (no
 * enrollment row) lands in its workspace. Specs that exercise the wizard must
 * accept both without knowing which state the fixture is in, so the only
 * assertion here is that the login form was actually left.
 */
export async function loginAnywhere(
  page: Page,
  user: { email: string; password: string } = TEST_USER,
): Promise<URL> {
  await fillLoginForm(page, user);
  await submitLogin(page, (url) => url.pathname !== '/login');
  return new URL(page.url());
}

export async function gotoWorkspace(page: Page, wsId: string, seg = ''): Promise<void> {
  await page.goto(`/workspace/${wsId}${seg}`, { waitUntil: 'domcontentloaded' });
}

/** The document collection endpoint — the only POST that creates a document. */
export const DOCUMENTS_API = '/api/v1/documents';

/**
 * Waits for the document COLLECTION upload request (the one that answers 201).
 *
 * `url().includes('/api/v1/documents')` also matches every background POST the
 * documents UI issues to a subroute: `POST /documents/versions/batch` (200, fired
 * whenever the visible document-id list changes, e.g. when the list refreshes
 * after a rejected upload), `/archive`, `/share`, folder creation. A wait with
 * that matcher can therefore resolve on an unrelated 200 that arrives between
 * setInputFiles and the real upload — the caller's 201 assertion then fails on a
 * perfectly healthy upload. Match the exact collection pathname so only the
 * upload itself can satisfy the wait; a missing upload still fails loudly with a
 * timeout naming the awaited request.
 */
export function waitForDocumentUpload(page: Page, timeout = 30_000): Promise<Response> {
  return page.waitForResponse(
    (res) => {
      if (res.request().method() !== 'POST') return false;
      try {
        return new URL(res.url()).pathname === DOCUMENTS_API;
      } catch {
        return false;
      }
    },
    { timeout },
  );
}

export interface ApiResult<T = unknown> {
  status: number;
  json: T | null;
  text: string;
}

/**
 * Authenticated JSON call executed INSIDE the logged-in browser context.
 *
 * Tests must keep using `login()` (real UI form submit, no token injection).
 * This helper exists only to arrange preconditions through the app's own API
 * surface, so it reuses the session the app already established: the bearer
 * token the app wrote to storage, plus the same CSRF double-submit handshake
 * the app's own client performs (middleware/csrf.py guards every mutating
 * method, Bearer or not).
 *
 * It never fabricates or bypasses a session — an unauthenticated call returns
 * 401 and the caller's exact-status assertion fails.
 */
export async function apiRequest<T = unknown>(
  page: Page,
  opts: { method: 'GET' | 'POST' | 'PATCH' | 'DELETE'; path: string; body?: unknown },
): Promise<ApiResult<T>> {
  return page.evaluate(
    async (o: { method: string; path: string; body: unknown }) => {
      const token = window.localStorage.getItem('vaeloom.accessToken');
      const headers: Record<string, string> = {};
      if (token) headers['Authorization'] = `Bearer ${token}`;

      if (o.method !== 'GET') {
        const csrfRes = await fetch('/csrf-token', { credentials: 'include' });
        const csrfJson = (await csrfRes.json()) as { csrf_token?: string };
        if (!csrfJson.csrf_token) throw new Error('CSRF token endpoint returned no token');
        headers['X-CSRF-Token'] = csrfJson.csrf_token;
        headers['Content-Type'] = 'application/json';
      }

      if (!headers['X-Workspace-ID']) {
        const urlParamsMatch = o.path.match(/[?&]workspace_?id=([a-f0-9-]+)/i);
        if (urlParamsMatch && urlParamsMatch[1]) {
          headers['X-Workspace-ID'] = urlParamsMatch[1];
        } else if (typeof window !== 'undefined') {
          const locMatch = window.location.pathname.match(/\/workspace\/([a-f0-9-]+)/i);
          if (locMatch && locMatch[1]) {
            headers['X-Workspace-ID'] = locMatch[1];
          }
        }
        if (!headers['X-Workspace-ID'] && o.body && typeof o.body === 'object') {
          const b = o.body as Record<string, unknown>;
          if (b['workspace_id']) headers['X-Workspace-ID'] = String(b['workspace_id']);
          else if (b['workspaceId']) headers['X-Workspace-ID'] = String(b['workspaceId']);
        }
      }

      const url = o.path.startsWith('/api/')
        ? o.path
        : `/api/v1${o.path.startsWith('/') ? '' : '/'}${o.path}`;
      const res = await fetch(url, {
        method: o.method,
        headers,
        credentials: 'include',
        body: o.body === null ? undefined : JSON.stringify(o.body),
      });
      const text = await res.text();
      let json: unknown = null;
      try {
        json = text ? JSON.parse(text) : null;
      } catch {
        json = null;
      }
      return { status: res.status, json, text };
    },
    { method: opts.method, path: opts.path, body: opts.body === undefined ? null : opts.body },
  ) as Promise<ApiResult<T>>;
}

/**
 * Fails loudly when a route did not actually render.
 *
 * Without this, a 404 page, a login redirect or a blank error boundary all look
 * "clean" to an axe scan (no violations) and to an overflow measurement
 * (scrollWidth === clientWidth), so both gates silently pass on broken pages.
 *
 * `marker` must be a locator that only the real page content can satisfy. The
 * sidebar and the top-nav breadcrumb share most route names ("Chat", "Memory",
 * "Approvals"), so a plain text search over the document is not discriminating.
 */
export async function expectRouteRendered(
  page: Page,
  opts: { seg: string; expectPath: string; marker: Locator },
): Promise<void> {
  const { seg, expectPath, marker } = opts;

  // A login redirect fails this; a client-side redirect stub (e.g.
  // /connectors -> /capabilities?category=connectors) satisfies it, which is why
  // the expected path is route data rather than a constant.
  try {
    await page.waitForURL((u) => u.pathname + u.search === expectPath, { timeout: 30_000 });
  } catch {
    throw new Error(
      `route ${seg || '(dashboard)'} never reached ${expectPath}; landed on ${page.url()} — ` +
        'a login redirect, 404 or client error must fail the gate, not satisfy it',
    );
  }

  const main = page.locator('main#main-content');
  await expect(main).toBeVisible({ timeout: 30_000 });

  // Both 404 pages render exactly one <h1> reading "404"; a gate that only
  // counts headings is satisfied by them.
  await expect(
    main.locator('h1', { hasText: /^\s*404\s*$/ }),
    `${seg} rendered the 404 page instead of the route`,
  ).toHaveCount(0);

  await expect(marker, `${seg} did not render its route-specific landmark`).toBeVisible({
    timeout: 30_000,
  });

  // Next.js can commit the route body a beat before it restores <title> during a
  // client-side redirect (e.g. /files -> /documents). An axe scan in that window
  // reports [document-title] against the navigation frame, not the settled page.
  // Wait for the title so the gates measure the route rather than the transition.
  await expect
    .poll(() => page.title(), {
      message: `${seg} left the document title empty after navigation`,
      timeout: 10_000,
    })
    .not.toBe('');
}
