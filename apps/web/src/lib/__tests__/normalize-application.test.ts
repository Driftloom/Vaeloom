import { normalizeApplication } from '../normalize-application';
import type { ApplicationResponse } from '../api-client';

function wireApp(): ApplicationResponse {
  // The shape `api.request` actually delivers: camelCased keys, snake_case
  // fields gone. This is the bug the helper exists for.
  return {
    id: 'app-1',
    workspace_id: 'ws-1',
    platform: 'linkedin',
    status: 'SUBMITTED',
    metadata: { title: 'Senior Engineer', company: 'StartupXYZ' },
  } as unknown as ApplicationResponse;
}

describe('normalizeApplication', () => {
  it('restores created_at from the camelCased wire key', () => {
    const app = normalizeApplication({
      ...wireApp(),
      createdAt: '2026-07-15T10:00:00Z',
    } as unknown as ApplicationResponse);
    expect(app.created_at).toBe('2026-07-15T10:00:00Z');
  });

  it('keeps an explicit snake_case value when both are present', () => {
    const app = normalizeApplication({
      ...wireApp(),
      created_at: '2026-07-15T10:00:00Z',
      createdAt: '2026-07-16T10:00:00Z',
    } as unknown as ApplicationResponse);
    expect(app.created_at).toBe('2026-07-15T10:00:00Z');
  });

  it('restores job_external_id so the title fallback works', () => {
    const app = normalizeApplication({
      ...wireApp(),
      metadata: {},
      jobExternalId: 'linkedin-12345',
    } as unknown as ApplicationResponse);
    expect(app.job_external_id).toBe('linkedin-12345');
  });

  it('restores submitted_at and outcome_at', () => {
    const app = normalizeApplication({
      ...wireApp(),
      submittedAt: '2026-07-15T09:00:00Z',
      outcomeAt: '2026-07-20T09:00:00Z',
    } as unknown as ApplicationResponse);
    expect(app.submitted_at).toBe('2026-07-15T09:00:00Z');
    expect(app.outcome_at).toBe('2026-07-20T09:00:00Z');
  });

  it('leaves fields absent on the wire absent, and passes metadata through', () => {
    const base = wireApp();
    const app = normalizeApplication(base);
    expect(app.created_at).toBeUndefined();
    expect(app.platform).toBe('linkedin');
    expect(app.metadata).toEqual({ title: 'Senior Engineer', company: 'StartupXYZ' });
  });
});
