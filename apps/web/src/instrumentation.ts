import * as Sentry from '@sentry/nextjs';
import { initErrorTracking } from '@/lib/error-tracking';

function resolveServerDsn(): string {
  const serverDsn = (process.env['SENTRY_DSN'] ?? '').trim();
  if (serverDsn) return serverDsn;
  return (process.env['NEXT_PUBLIC_SENTRY_DSN'] ?? '').trim();
}

export async function register(): Promise<void> {
  const dsn = resolveServerDsn();
  if (!dsn) return;

  const runtime = process.env['NEXT_RUNTIME'];
  if (runtime === 'nodejs' || runtime === 'edge') {
    initErrorTracking(dsn);
  }
}

export const onRequestError: typeof Sentry.captureRequestError = (...args) => {
  if (!resolveServerDsn()) return;
  return Sentry.captureRequestError(...args);
};
