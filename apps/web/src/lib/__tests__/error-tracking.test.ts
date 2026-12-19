/**
 * Error tracking (plan T8 + conditional Sentry integration).
 *
 * The prior implementation was console-only yet the crash UI still told users
 * "our team has been notified" — a claim with no destination behind it. These
 * tests pin both the custom report endpoint behavior and the conditional,
 * PII-scrubbed Sentry integration:
 *   1. With no destination (`NEXT_PUBLIC_ERROR_REPORT_URL` or
 *      `NEXT_PUBLIC_SENTRY_DSN`), nothing is transmitted and
 *      `isReportingEnabled()` is false.
 *   2. With `NEXT_PUBLIC_ERROR_REPORT_URL`, an error is transmitted over the
 *      network (beacon first, fetch fallback) carrying a real envelope.
 *   3. With `NEXT_PUBLIC_SENTRY_DSN`, Sentry initializes without tracing and
 *      strips PII/secrets before dispatch.
 */

import * as Sentry from '@sentry/nextjs';
import {
  ErrorTracker,
  captureError,
  captureEvent,
  initErrorTracking,
  isReportingEnabled,
  resetErrorTrackingForTests,
  sanitizeSentryEvent,
  type SentryErrorEvent,
} from '@/lib/error-tracking';

jest.mock('@sentry/nextjs', () => ({
  init: jest.fn(),
  setUser: jest.fn(),
  addBreadcrumb: jest.fn(),
  captureException: jest.fn(),
  withScope: jest.fn((cb: (scope: { setUser: jest.Mock; setExtras: jest.Mock }) => void) => {
    cb({ setUser: jest.fn(), setExtras: jest.fn() });
  }),
}));

const ENDPOINT = 'https://collector.test.invalid/client-errors';

let beaconSpy: jest.Mock;
let fetchSpy: jest.Mock;

beforeEach(() => {
  jest.clearAllMocks();
  resetErrorTrackingForTests();
  delete process.env['NEXT_PUBLIC_SENTRY_DSN'];
  delete process.env['NEXT_PUBLIC_ERROR_REPORT_URL'];
  beaconSpy = jest.fn(() => true);
  fetchSpy = jest.fn(() => Promise.resolve({ ok: true }));
  Object.defineProperty(window.navigator, 'sendBeacon', {
    value: beaconSpy,
    configurable: true,
  });
  (global as unknown as { fetch: jest.Mock }).fetch = fetchSpy;
});

describe('isReportingEnabled', () => {
  it('is false with no destination configured', () => {
    expect(isReportingEnabled()).toBe(false);
  });

  it('is true only when a non-blank endpoint or Sentry DSN is set', () => {
    process.env['NEXT_PUBLIC_ERROR_REPORT_URL'] = '   ';
    expect(isReportingEnabled()).toBe(false);
    process.env['NEXT_PUBLIC_ERROR_REPORT_URL'] = ENDPOINT;
    expect(isReportingEnabled()).toBe(true);
    delete process.env['NEXT_PUBLIC_ERROR_REPORT_URL'];
    process.env['NEXT_PUBLIC_SENTRY_DSN'] = 'https://pub@example.ingest.sentry.io/42';
    expect(isReportingEnabled()).toBe(true);
  });
});

describe('captureError — console fallback (no destination)', () => {
  it('does not transmit and reports "not sent"', () => {
    const errSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
    const debugSpy = jest.spyOn(console, 'debug').mockImplementation(() => {});

    const sent = captureError(new Error('boom'), { route: 'settings' });

    expect(sent).toBe(false);
    expect(beaconSpy).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(Sentry.init).not.toHaveBeenCalled();
    expect(errSpy).toHaveBeenCalledWith('[ErrorTracker]', 'boom', { route: 'settings' });
    errSpy.mockRestore();
    debugSpy.mockRestore();
  });
});

describe('captureError — real destination', () => {
  beforeEach(() => {
    process.env['NEXT_PUBLIC_ERROR_REPORT_URL'] = ENDPOINT;
  });

  it('dispatches via sendBeacon and returns true', () => {
    const errSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
    const sent = captureError(new Error('kaboom'), { route: 'vault' });
    errSpy.mockRestore();

    expect(sent).toBe(true);
    // When a destination is wired, it must not also spam the console path.
    expect(errSpy).not.toHaveBeenCalled();
    expect(beaconSpy).toHaveBeenCalledTimes(1);
    expect(fetchSpy).not.toHaveBeenCalled();
    const [url] = beaconSpy.mock.calls[0] as [string, unknown];
    expect(url).toBe(ENDPOINT);
  });

  it('sends a structured envelope and falls back to fetch keepalive when beacon is unavailable', () => {
    Object.defineProperty(window.navigator, 'sendBeacon', {
      value: undefined,
      configurable: true,
    });
    const errSpy = jest.spyOn(console, 'error').mockImplementation(() => {});

    const sent = captureError(new Error('no-beacon'), { route: 'tasks' });
    errSpy.mockRestore();

    expect(sent).toBe(true);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(ENDPOINT);
    expect(init.method).toBe('POST');
    expect(init.keepalive).toBe(true);
    expect(init.credentials).toBe('omit');

    const envelope = JSON.parse(init.body as string);
    expect(envelope).toMatchObject({
      kind: 'error',
      message: 'no-beacon',
      context: { route: 'tasks' },
    });
    expect(typeof envelope.occurredAt).toBe('string');
    expect(envelope.stack).toContain('no-beacon');
  });

  it('attaches the signed-in user to the envelope', () => {
    Object.defineProperty(window.navigator, 'sendBeacon', {
      value: undefined,
      configurable: true,
    });
    const infoSpy = jest.spyOn(console, 'info').mockImplementation(() => {});
    ErrorTracker.setUser('user-42');
    infoSpy.mockRestore();
    const errSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
    captureError(new Error('with-user'));
    errSpy.mockRestore();

    const [, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(init.body as string).userId).toBe('user-42');
  });
});

describe('captureEvent', () => {
  it('is a no-op signal when reporting is disabled', () => {
    const infoSpy = jest.spyOn(console, 'info').mockImplementation(() => {});
    expect(captureEvent('cta_clicked', { id: 'x' })).toBe(false);
    expect(beaconSpy).not.toHaveBeenCalled();
    infoSpy.mockRestore();
  });

  it('transmits an event envelope when a destination is set', () => {
    process.env['NEXT_PUBLIC_ERROR_REPORT_URL'] = ENDPOINT;
    Object.defineProperty(window.navigator, 'sendBeacon', {
      value: undefined,
      configurable: true,
    });
    expect(captureEvent('cta_clicked', { id: 'x' })).toBe(true);
    const [, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    const envelope = JSON.parse(init.body as string);
    expect(envelope.kind).toBe('event');
    expect(envelope.name).toBe('cta_clicked');
    expect(envelope.context).toEqual({ id: 'x' });
  });
});

describe('error-tracking with conditional Sentry', () => {
  it('stays disabled and never initializes Sentry when DSN is unset', () => {
    const errorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
    const debugSpy = jest.spyOn(console, 'debug').mockImplementation(() => {});
    expect(isReportingEnabled()).toBe(false);
    expect(initErrorTracking()).toBe(false);
    expect(captureError(new Error('offline failure'))).toBe(false);
    expect(Sentry.init).not.toHaveBeenCalled();
    errorSpy.mockRestore();
    debugSpy.mockRestore();
  });

  it('initializes Sentry with zero tracing and strips PII on setUser/captureError', () => {
    process.env['NEXT_PUBLIC_SENTRY_DSN'] = 'https://pub@example.ingest.sentry.io/42';
    const infoSpy = jest.spyOn(console, 'info').mockImplementation(() => {});

    expect(isReportingEnabled()).toBe(true);
    ErrorTracker.setUser('user-abc', { email: 'demo@vaeloom.app', name: 'Demo User' });

    expect(Sentry.init).toHaveBeenCalledTimes(1);
    expect(Sentry.init).toHaveBeenCalledWith(
      expect.objectContaining({
        dsn: 'https://pub@example.ingest.sentry.io/42',
        tracesSampleRate: 0,
        beforeSend: expect.any(Function),
      }),
    );
    expect(Sentry.setUser).toHaveBeenCalledWith({ id: 'user-abc' });

    expect(
      captureError(new Error('boom'), { authorization: 'Bearer xyz', route: '/workspace' }),
    ).toBe(true);
    expect(Sentry.captureException).toHaveBeenCalledTimes(1);
    infoSpy.mockRestore();
  });

  it('scrubs headers, cookies, user PII, and secret extras in sanitizeSentryEvent', () => {
    const rawEvent = {
      user: {
        id: 'u-1',
        email: 'user@example.com',
        username: 'user',
        ip_address: '10.0.0.1',
      },
      request: {
        headers: {
          authorization: 'Bearer secret',
          cookie: 'vaeloom_at=jwt',
          'x-csrf-token': 'tok',
          'user-agent': 'jest',
        },
        cookies: { vaeloom_at: 'jwt' },
        data: { password: 'p@ss', workspaceId: 'ws-1' },
      },
      extra: { api_key: 'sk-123', section: 'resume' },
    } as unknown as SentryErrorEvent;

    const clean = sanitizeSentryEvent(rawEvent);
    expect(clean.user).toEqual({ id: 'u-1' });
    expect(clean.request?.cookies).toBeUndefined();
    expect(clean.request?.headers).toEqual({
      authorization: '[Filtered]',
      cookie: '[Filtered]',
      'x-csrf-token': '[Filtered]',
      'user-agent': 'jest',
    });
    expect(clean.request?.data).toEqual({
      password: '[Filtered]',
      workspaceId: 'ws-1',
    });
    expect(clean.extra).toEqual({
      api_key: '[Filtered]',
      section: 'resume',
    });
  });

  it('scrubs request URL queries, tag URLs, and breadcrumb messages/urls/data', () => {
    const rawEvent = {
      request: {
        url: 'https://app.vaeloom.app/workspace/ws-1/search?q=private-notes#section',
        query_string: 'q=private-notes',
      },
      tags: {
        url: 'https://app.vaeloom.app/workspace/ws-1?token=secret',
        route: '/workspace/[workspaceId]',
        access_token: 'tok-secret',
      },
      breadcrumbs: [
        {
          category: 'navigation',
          message: 'Navigated to https://app.vaeloom.app/memory?query=salary',
          url: 'https://app.vaeloom.app/memory?query=salary#top',
          data: {
            url: 'https://app.vaeloom.app/memory?query=salary',
            from: '/workspace/ws-1?tab=secret',
            route: '/workspace/[workspaceId]',
            api_key: 'sk-secret',
          },
        },
        {
          category: 'xhr',
          data: { href: 'https://api.vaeloom.app/search?q=private' },
        },
      ],
    } as unknown as SentryErrorEvent;

    const clean = sanitizeSentryEvent(rawEvent);
    expect(clean.request?.url).toBe('https://app.vaeloom.app/workspace/ws-1/search');
    expect(clean.request?.query_string).toBe('[Filtered]');
    expect(clean.tags).toEqual({
      url: 'https://app.vaeloom.app/workspace/ws-1',
      route: '/workspace/[workspaceId]',
      access_token: '[Filtered]',
    });

    const crumbs = clean.breadcrumbs as unknown as Array<Record<string, unknown>>;
    expect(crumbs[0]).toMatchObject({
      message: 'Navigated to https://app.vaeloom.app/memory',
      url: 'https://app.vaeloom.app/memory',
      data: {
        url: 'https://app.vaeloom.app/memory',
        from: '/workspace/ws-1',
        route: '/workspace/[workspaceId]',
        api_key: '[Filtered]',
      },
    });
    expect((crumbs[1]?.data as Record<string, unknown>).href).toBe(
      'https://api.vaeloom.app/search',
    );
  });
});
