import * as Sentry from '@sentry/nextjs';
import { initErrorTracking } from '@/lib/error-tracking';
import { onRequestError, register } from '../instrumentation';

jest.mock('@sentry/nextjs', () => ({
  captureRequestError: jest.fn(() => 'captured'),
}));

jest.mock('@/lib/error-tracking', () => ({
  initErrorTracking: jest.fn(() => true),
}));

describe('instrumentation DSN resolution', () => {
  const originalEnv = process.env;

  beforeEach(() => {
    jest.clearAllMocks();
    process.env = { ...originalEnv };
    delete process.env['SENTRY_DSN'];
    delete process.env['NEXT_PUBLIC_SENTRY_DSN'];
    delete process.env['NEXT_RUNTIME'];
  });

  afterAll(() => {
    process.env = originalEnv;
  });

  it('prefers trimmed SENTRY_DSN on the Node.js runtime', async () => {
    process.env['SENTRY_DSN'] = '  https://server@example.invalid/1  ';
    process.env['NEXT_PUBLIC_SENTRY_DSN'] = 'https://public@example.invalid/2';
    process.env['NEXT_RUNTIME'] = 'nodejs';

    await register();

    expect(initErrorTracking).toHaveBeenCalledWith('https://server@example.invalid/1');
  });

  it('falls back to trimmed NEXT_PUBLIC_SENTRY_DSN when SENTRY_DSN is blank', async () => {
    process.env['SENTRY_DSN'] = '   ';
    process.env['NEXT_PUBLIC_SENTRY_DSN'] = '  https://public@example.invalid/2  ';
    process.env['NEXT_RUNTIME'] = 'edge';

    await register();

    expect(initErrorTracking).toHaveBeenCalledWith('https://public@example.invalid/2');
  });

  it('does not initialize on the browser runtime or without a non-blank DSN', async () => {
    process.env['SENTRY_DSN'] = 'https://server@example.invalid/1';
    process.env['NEXT_RUNTIME'] = 'browser';
    await register();
    expect(initErrorTracking).not.toHaveBeenCalled();

    process.env['NEXT_RUNTIME'] = 'nodejs';
    process.env['SENTRY_DSN'] = '   ';
    process.env['NEXT_PUBLIC_SENTRY_DSN'] = '   ';
    await register();
    expect(initErrorTracking).not.toHaveBeenCalled();
  });

  it('forwards onRequestError only when a non-blank DSN exists', () => {
    const args = [new Error('boom'), {}, {}] as unknown as Parameters<typeof onRequestError>;

    expect(onRequestError(...args)).toBeUndefined();
    expect(Sentry.captureRequestError).not.toHaveBeenCalled();

    process.env['SENTRY_DSN'] = '  https://server@example.invalid/1  ';
    expect(onRequestError(...args)).toBe('captured');
    expect(Sentry.captureRequestError).toHaveBeenCalledWith(...args);
  });
});
