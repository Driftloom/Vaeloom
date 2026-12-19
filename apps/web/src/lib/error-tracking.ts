import * as Sentry from '@sentry/nextjs';

export interface ErrorContext {
  [key: string]: unknown;
}

export type EventName = string;
export type EventProperties = Record<string, unknown>;

type InitOptions = Parameters<typeof Sentry.init>[0];
type BeforeSend = NonNullable<InitOptions['beforeSend']>;
export type SentryErrorEvent = Parameters<BeforeSend>[0];

const SENSITIVE_KEY_MARKERS = [
  'authorization',
  'cookie',
  'csrf',
  'password',
  'passwd',
  'token',
  'secret',
  'api_key',
  'apikey',
  'encryption_key',
  'jwt',
];
const FILTERED = '[Filtered]';

let sentryInitializedForDsn: string | null = null;

function getSentryDsn(): string {
  return (process.env['NEXT_PUBLIC_SENTRY_DSN'] ?? '').trim();
}

function getReportEndpoint(): string {
  return (process.env['NEXT_PUBLIC_ERROR_REPORT_URL'] ?? '').trim();
}

function isSensitiveKey(key: string): boolean {
  const lower = key.toLowerCase();
  return SENSITIVE_KEY_MARKERS.some((marker) => lower.includes(marker));
}

function stripUrlQuery(value: string): string {
  const cut = value.search(/[?#]/);
  return cut === -1 ? value : value.slice(0, cut);
}

const BREADCRUMB_URL_KEYS = new Set(['url', 'uri', 'href', 'path', 'from', 'to']);

function sanitizeBreadcrumbData(data: Record<string, unknown>): Record<string, unknown> {
  const scrubbed = scrubSensitiveContext(data) ?? {};
  for (const [key, value] of Object.entries(scrubbed)) {
    if (
      typeof value === 'string' &&
      (BREADCRUMB_URL_KEYS.has(key.toLowerCase()) ||
        value.startsWith('/') ||
        /^https?:\/\//i.test(value))
    ) {
      scrubbed[key] = stripUrlQuery(value);
    }
  }
  return scrubbed;
}

function sanitizeBreadcrumb(crumb: Record<string, unknown>): Record<string, unknown> {
  const next: Record<string, unknown> = { ...crumb };
  if (typeof next['message'] === 'string') {
    next['message'] = stripUrlQuery(next['message']);
  }
  if (typeof next['url'] === 'string') {
    next['url'] = stripUrlQuery(next['url']);
  }
  const data = next['data'];
  if (data && typeof data === 'object' && !Array.isArray(data)) {
    next['data'] = sanitizeBreadcrumbData(data as Record<string, unknown>);
  }
  return next;
}

export function scrubSensitiveContext(
  input: Record<string, unknown> | undefined,
  depth = 3,
): Record<string, unknown> | undefined {
  if (!input || depth <= 0) return input;
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(input)) {
    if (isSensitiveKey(k)) {
      out[k] = FILTERED;
    } else if (v && typeof v === 'object' && !Array.isArray(v)) {
      out[k] = scrubSensitiveContext(v as Record<string, unknown>, depth - 1);
    } else {
      out[k] = v;
    }
  }
  return out;
}

export function sanitizeSentryEvent(event: SentryErrorEvent): SentryErrorEvent {
  if (event.user) {
    const safeUser: Record<string, unknown> = {};
    if (event.user.id !== undefined) {
      safeUser['id'] = event.user.id;
    }
    event.user = safeUser as SentryErrorEvent['user'];
  }

  if (event.request) {
    if (event.request.headers) {
      event.request.headers = scrubSensitiveContext(
        event.request.headers as Record<string, unknown>,
      ) as Record<string, string>;
    }
    if ('cookies' in event.request) {
      delete event.request.cookies;
    }
    if (event.request.data && typeof event.request.data === 'object') {
      event.request.data = scrubSensitiveContext(event.request.data as Record<string, unknown>);
    }
    if (typeof event.request.url === 'string') {
      event.request.url = stripUrlQuery(event.request.url);
    }
    if ('query_string' in event.request) {
      event.request.query_string = FILTERED;
    }
  }

  if (event.extra) {
    event.extra = scrubSensitiveContext(event.extra);
  }

  if (event.tags) {
    const tags = scrubSensitiveContext(event.tags as Record<string, unknown>) ?? {};
    for (const [key, value] of Object.entries(tags)) {
      if (typeof value === 'string' && value !== FILTERED) {
        tags[key] = stripUrlQuery(value);
      }
    }
    event.tags = tags as SentryErrorEvent['tags'];
  }

  if (Array.isArray(event.breadcrumbs)) {
    event.breadcrumbs = event.breadcrumbs.map((crumb) =>
      sanitizeBreadcrumb(crumb as unknown as Record<string, unknown>),
    ) as unknown as SentryErrorEvent['breadcrumbs'];
  }

  return event;
}

export function initErrorTracking(explicitDsn?: string): boolean {
  const dsn = (explicitDsn ?? getSentryDsn()).trim();
  if (!dsn) return false;
  if (sentryInitializedForDsn === dsn) return true;

  Sentry.init({
    dsn,
    environment: process.env['NEXT_PUBLIC_ENVIRONMENT'] || process.env['NODE_ENV'] || 'development',
    tracesSampleRate: 0,
    ignoreErrors: ['AbortError'],
    beforeSend(event) {
      return sanitizeSentryEvent(event);
    },
  });
  sentryInitializedForDsn = dsn;
  return true;
}

export function resetErrorTrackingForTests(): void {
  sentryInitializedForDsn = null;
}

export function isReportingEnabled(): boolean {
  return Boolean(getSentryDsn() || getReportEndpoint());
}

class ErrorTrackerImpl {
  private userId: string | null = null;
  private userTraits: { email?: string; name?: string } | null = null;

  setUser(userId: string, traits?: { email?: string; name?: string }): void {
    this.userId = userId;
    this.userTraits = traits ?? null;
    if (getSentryDsn() && initErrorTracking()) {
      // Only attach opaque id to Sentry — never email/name PII.
      Sentry.setUser({ id: userId });
    }
    console.info('[ErrorTracker] User set:', userId, traits ?? ''); // eslint-disable-line no-console
  }

  clearUser(): void {
    this.userId = null;
    this.userTraits = null;
    if (sentryInitializedForDsn) {
      Sentry.setUser(null);
    }
    console.info('[ErrorTracker] User cleared'); // eslint-disable-line no-console
  }

  captureError(error: Error, context?: ErrorContext): boolean {
    const dsn = getSentryDsn();
    const endpoint = getReportEndpoint();

    if (!dsn && !endpoint) {
      console.error('[ErrorTracker]', error.message, context ?? '');
      if (error.stack) {
        console.debug('[ErrorTracker] Stack:', error.stack); // eslint-disable-line no-console
      }
      return false;
    }

    const scrubbedContext = scrubSensitiveContext(context);
    let reported = false;

    if (dsn && initErrorTracking(dsn)) {
      Sentry.withScope((scope) => {
        if (this.userId) {
          scope.setUser({ id: this.userId });
        }
        if (scrubbedContext) {
          scope.setExtras(scrubbedContext);
        }
        Sentry.captureException(error);
      });
      reported = true;
    }

    if (endpoint) {
      const envelope = {
        kind: 'error',
        message: error.message,
        stack: error.stack ?? '',
        context: scrubbedContext,
        occurredAt: new Date().toISOString(),
        ...(this.userId ? { userId: this.userId } : {}),
        ...(this.userTraits ? { userTraits: this.userTraits } : {}),
      };
      reported = this.transmit(endpoint, envelope) || reported;
    }

    return reported;
  }

  captureEvent(name: EventName, properties?: EventProperties): boolean {
    const dsn = getSentryDsn();
    const endpoint = getReportEndpoint();
    if (!dsn && !endpoint) {
      return false;
    }

    const scrubbedProps = scrubSensitiveContext(properties);
    let sent = false;

    if (dsn && initErrorTracking(dsn)) {
      Sentry.addBreadcrumb({
        category: 'app.event',
        message: name,
        data: scrubbedProps,
        level: 'info',
      });
      sent = true;
    }

    if (endpoint) {
      const envelope = {
        kind: 'event',
        name,
        context: scrubbedProps,
        occurredAt: new Date().toISOString(),
        ...(this.userId ? { userId: this.userId } : {}),
        ...(this.userTraits ? { userTraits: this.userTraits } : {}),
      };
      sent = this.transmit(endpoint, envelope) || sent;
    }

    return sent;
  }

  private transmit(endpoint: string, payload: unknown): boolean {
    const body = JSON.stringify(payload);
    if (
      typeof window !== 'undefined' &&
      typeof window.navigator !== 'undefined' &&
      typeof window.navigator.sendBeacon === 'function'
    ) {
      try {
        const ok = window.navigator.sendBeacon(endpoint, body);
        if (ok) return true;
      } catch {
        // fall back to fetch
      }
    }

    try {
      if (typeof fetch === 'function') {
        void fetch(endpoint, {
          method: 'POST',
          body,
          keepalive: true,
          credentials: 'omit',
          headers: {
            'Content-Type': 'application/json',
          },
        });
        return true;
      }
    } catch {
      return false;
    }

    return false;
  }
}

export const ErrorTracker = new ErrorTrackerImpl();

export function captureError(error: Error, context?: ErrorContext): boolean {
  return ErrorTracker.captureError(error, context);
}

export function captureEvent(name: EventName, properties?: EventProperties): boolean {
  return ErrorTracker.captureEvent(name, properties);
}
