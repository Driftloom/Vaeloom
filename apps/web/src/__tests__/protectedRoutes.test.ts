import { isProtectedPath, matchesProtectedPrefix } from '@/lib/protected-routes';

/**
 * The protected-prefix check must match a path SEGMENT, not a string prefix.
 *
 * `startsWith('/workspace')` also matched `/workspace-invite`, the public
 * workspace-invitation page: an unauthenticated invitee following the
 * emailed link was bounced to /login and the invitation token was lost.
 */
describe('protected route matching', () => {
  it('protects the workspace index', () => {
    expect(isProtectedPath('/workspace')).toBe(true);
  });

  it('protects a workspace sub-page', () => {
    expect(isProtectedPath('/workspace/ws-1/settings')).toBe(true);
  });

  it('protects the onboarding wizard', () => {
    // The wizard writes to the caller's own enrollment row on every step, so
    // it needs a session before the first request, not after it fails.
    expect(isProtectedPath('/onboarding')).toBe(true);
  });

  it('does not treat an onboarding prefix as a segment match', () => {
    expect(isProtectedPath('/onboarding-preview')).toBe(false);
  });

  it('does not protect the public workspace-invitation page', () => {
    expect(isProtectedPath('/invite-workspace/inv-token-abc')).toBe(false);
  });

  it('does not protect a path that merely starts with the same letters', () => {
    // The regression: this path used to be swallowed by the /workspace prefix.
    expect(isProtectedPath('/workspace-invite/inv-token-abc')).toBe(false);
  });

  it('leaves the organization invitation page public', () => {
    expect(isProtectedPath('/invite/org-token')).toBe(false);
  });

  it('matches a protected prefix only on a segment boundary', () => {
    expect(matchesProtectedPrefix('/workspace', '/workspace')).toBe(true);
    expect(matchesProtectedPrefix('/workspace/x', '/workspace')).toBe(true);
    expect(matchesProtectedPrefix('/workspacex', '/workspace')).toBe(false);
    expect(matchesProtectedPrefix('/workspace-invite/x', '/workspace')).toBe(false);
  });
});
