/**
 * Client-side route protection rules.
 *
 * Kept in its own module (no `next/server` import) so it can be unit-tested
 * directly: the middleware file itself pulls in the edge runtime and cannot be
 * imported under the jsdom test environment.
 */

/**
 * Prefixes whose pages require an authenticated session.
 *
 * `/workspace` covers the app (index or `/workspace/<id>/...`). `/onboarding`
 * is protected too: it writes to the caller's own enrollment row on every
 * step, so an anonymous visitor has nothing to act on and used to reach a
 * wizard that failed its first request.
 */
export const PROTECTED_PREFIXES = ['/workspace', '/onboarding'];

/**
 * Segment-aware prefix match.
 *
 * A protected prefix owns a path SEGMENT, not a string prefix. The plain
 * `startsWith('/workspace')` also matched `/workspace-invite`, a public
 * invitation page: an unauthenticated invitee following the emailed link was
 * bounced to /login and the invitation token was lost on the way.
 * `/workspace` and `/workspace/...` are protected; `/workspace-invite` is not.
 */
export function matchesProtectedPrefix(pathname: string, prefix: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

/** Whether a pathname requires an authenticated session. */
export function isProtectedPath(pathname: string): boolean {
  return PROTECTED_PREFIXES.some((prefix) => matchesProtectedPrefix(pathname, prefix));
}
