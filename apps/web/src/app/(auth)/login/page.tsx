'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useAuth } from '../../../hooks/useAuth';
import { ApiError, api as apiClient } from '../../../lib/api';
import { useToast } from '@/components/shared/Toast';
import { isSupabaseConfigured } from '@/lib/supabase/client';

const EMAIL_RE = /^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/;

// Set only by `scripts/demo.mjs` (the local seeded demo, which also prints
// these credentials to the terminal). In demo mode the backend has no SSO
// providers configured, so the social buttons could only fail -- hide them
// and show the seeded account instead. Never set in a real deployment.
const DEMO_MODE = process.env['NEXT_PUBLIC_DEMO_MODE'] === 'true';
const DEMO_EMAIL = process.env['NEXT_PUBLIC_DEMO_EMAIL'] ?? 'demo@vaeloom.app';
const DEMO_PASSWORD = process.env['NEXT_PUBLIC_DEMO_PASSWORD'] ?? 'demo1234';

function sanitizeRedirect(raw: string | null): string | null {
  if (!raw) return null;
  if (!raw.startsWith('/') || raw.startsWith('//') || raw.includes('\\')) return null;
  if (/[\u0000-\u001f\u007f]/.test(raw)) return null;
  return raw;
}

function getRedirectFromWindow(): string | null {
  if (typeof window === 'undefined') return null;
  return sanitizeRedirect(new URLSearchParams(window.location.search).get('redirect'));
}

function LoginForm() {
  const router = useRouter();
  const [redirect, setRedirect] = useState<string | null>(null);
  const { login, verifyMfa } = useAuth();
  const { toast } = useToast();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [hydrated, setHydrated] = useState(false);
  const [mfaChallenge, setMfaChallenge] = useState<{ required: boolean; token: string } | null>(
    null,
  );
  const [mfaCode, setMfaCode] = useState('');
  const [errors, setErrors] = useState<{ email?: string; password?: string; form?: string }>({});
  const [submitting, setSubmitting] = useState(false);
  const [focusedField, setFocusedField] = useState<string | null>(null);

  useEffect(() => {
    setRedirect(getRedirectFromWindow());
    setHydrated(true);
  }, []);

  async function handleSSO(provider: 'google' | 'microsoft') {
    // 1. If Supabase Auth is configured, use standard Supabase OAuth flow
    if (isSupabaseConfigured()) {
      try {
        const { createClient } = await import('@/lib/supabase/client');
        const supabase = createClient();
        const callbackUrl = `${window.location.origin}/auth/callback${redirect ? `?redirect=${encodeURIComponent(redirect)}` : ''}`;
        const { error } = await supabase.auth.signInWithOAuth({
          provider: provider === 'microsoft' ? 'azure' : 'google',
          options: {
            redirectTo: callbackUrl,
          },
        });
        if (error) throw error;
        return;
      } catch (err: any) {
        toast({
          tone: 'error',
          title: `${provider} Sign-in failed`,
          detail: err?.message || 'Failed to initiate OAuth',
        });
        return;
      }
    }

    // 2. Fallback to native custom SSO
    try {
      const redirectUri =
        provider === 'google'
          ? `${window.location.origin}/callback`
          : `${window.location.origin}/auth/callback`;
      const res = await apiClient.request<{ auth_url?: string; authUrl?: string }>(
        `/auth/sso/${provider}?redirect_uri=${encodeURIComponent(redirectUri)}`,
      );
      const url =
        (res as Record<string, string>)['auth_url'] ?? (res as Record<string, string>)['authUrl'];
      if (url) {
        sessionStorage.setItem('vaeloom.sso.provider', provider);
        if (redirect) sessionStorage.setItem('vaeloom.sso.redirect', redirect);
        window.location.href = url;
        return;
      }
      toast({
        tone: 'info',
        title: `${provider} SSO`,
        detail: 'No auth URL returned — check SSO provider configuration.',
      });
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : 'SSO not configured';
      if (msg.includes('Unsupported SSO provider') || msg.includes('not configured')) {
        toast({
          tone: 'info',
          title: 'SSO not enabled',
          detail: `${provider} SSO requires configuration. Set up Supabase Auth or sso_providers.`,
        });
      } else {
        toast({ tone: 'error', title: 'SSO failed', detail: msg });
      }
    }
  }

  function validate(inputEmail = email, inputPassword = password): boolean {
    const e: typeof errors = {};
    if (!inputEmail) e.email = 'Email is required';
    else if (!EMAIL_RE.test(inputEmail)) e.email = 'Enter a valid email';
    if (!inputPassword) e.password = 'Password is required';
    setErrors(e);
    return Object.keys(e).length === 0;
  }

  async function navigateAfterAuth() {
    if (redirect) {
      router.push(redirect);
      return;
    }
    try {
      const { api } = await import('../../../lib/api');
      // First-login routing is a server fact, not a client guess: an
      // unfinished enrollment always wins over the workspace guess.
      const me = await api.me();
      if (me.onboardingRequired) {
        router.push('/onboarding');
        return;
      }
      const workspaces = await api.listWorkspaces();
      if (Array.isArray(workspaces) && workspaces.length > 0 && workspaces[0]?.id) {
        router.push(`/workspace/${workspaces[0].id}`);
        return;
      }
      const ws = me?.workspaces;
      if (ws && ws.length > 0 && ws[0]?.id) {
        router.push(`/workspace/${ws[0].id}`);
        return;
      }
    } catch {
      // ignore, fall through to /
    }
    router.push('/');
  }

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const formEmail =
      (form.elements.namedItem('email') as HTMLInputElement | null)?.value?.trim() || email.trim();
    const formPassword =
      (form.elements.namedItem('password') as HTMLInputElement | null)?.value || password;

    if (!validate(formEmail, formPassword)) return;
    setSubmitting(true);
    setErrors({});
    try {
      const loginRes = await login(formEmail, formPassword);
      if (loginRes && (loginRes as any).mfaRequired && (loginRes as any).mfaToken) {
        setMfaChallenge({ required: true, token: (loginRes as any).mfaToken });
        return;
      }
      await navigateAfterAuth();
    } catch (err) {
      const message = err instanceof ApiError ? err.message : 'Invalid credentials';
      setErrors({ form: message });
    } finally {
      setSubmitting(false);
    }
  }

  async function onMfaSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!mfaCode || mfaCode.trim().length < 6) {
      setErrors({ form: 'Please enter a valid 6-digit code or recovery code' });
      return;
    }
    setSubmitting(true);
    setErrors({});
    try {
      if (!mfaChallenge?.token) throw new Error('MFA challenge token missing');
      await verifyMfa(mfaChallenge.token, mfaCode.trim());
      await navigateAfterAuth();
    } catch (err: any) {
      const message = err instanceof ApiError ? err.message : err?.message || 'Verification failed';
      setErrors({ form: message });
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen flex">
      {/* Left Panel - Branding */}
      <div className="hidden lg:flex lg:w-1/2 relative overflow-hidden">
        {/* Content */}
        <div className="relative z-10 flex flex-col justify-center px-16 lg:px-20">
          {/* Logo */}
          <div className="mb-12 animate-fade-in">
            <div className="flex items-center gap-3 mb-2">
              <div className="w-10 h-10 rounded-xl bg-linear-to-br from-primary-500 to-accent-400 flex items-center justify-center shadow-glow">
                <span className="text-white font-bold text-lg">V</span>
              </div>
              <span className="text-2xl font-bold text-text">Vaeloom</span>
            </div>
          </div>

          {/* Headline */}
          <p className="text-4xl lg:text-5xl font-bold text-text leading-tight mb-6 animate-slide-up">
            Your AI-powered
            <br />
            <span className="gradient-text">memory platform</span>
          </p>

          <p className="text-lg text-text-muted max-w-md animate-slide-up stagger-1">
            Organize your thoughts, automate workflows, and let AI agents handle the busywork while
            you focus on what matters.
          </p>

          {/* Feature pills */}
          <div className="flex flex-wrap gap-3 mt-10 animate-slide-up stagger-2">
            {['Memory-first AI', '8 Smart Agents', 'Enterprise Ready'].map((feature) => (
              <span
                key={feature}
                className="px-4 py-2 rounded-full bg-surface-200/50 border border-border text-sm text-text-300"
              >
                {feature}
              </span>
            ))}
          </div>
        </div>
      </div>

      {/* Right Panel - Form */}
      <div className="flex-1 flex items-center justify-center py-4 sm:py-6 lg:py-8 px-4 sm:px-8 relative min-h-0 overflow-y-auto overscroll-y-contain">
        <div className="w-full max-w-[400px] relative z-10 my-auto">
          {/* Mobile logo */}
          <div className="lg:hidden text-center mb-6">
            <div className="inline-flex items-center gap-2 mb-3">
              <div className="w-10 h-10 rounded-xl bg-linear-to-br from-primary-500 to-accent-400 flex items-center justify-center">
                <span className="text-white font-bold text-lg">V</span>
              </div>
              <span className="text-2xl font-bold text-text">Vaeloom</span>
            </div>
          </div>

          {/* Welcome text */}
          <div className="mb-4 sm:mb-6">
            {/* Narrow auth card: the page keeps its own heading block rather than
                a full-width PageHeader, but the type scale is the app scale. */}
            <h1 className="text-2xl sm:text-3xl font-display font-medium text-text mb-1.5">
              {mfaChallenge ? 'Two-Factor Verification' : 'Welcome back'}
            </h1>
            <p className="text-sm text-text-muted">
              {mfaChallenge
                ? 'Enter the 6-digit code from your authenticator app or an emergency recovery code'
                : 'Sign in to continue to your workspace'}
            </p>
          </div>

          {/* Form card */}
          <div className="bg-surface-50 border border-border rounded-2xl p-5 sm:p-6 lg:p-7 shadow-card">
            {mfaChallenge ? (
              <form onSubmit={onMfaSubmit} className="space-y-4" suppressHydrationWarning>
                <div className="space-y-2">
                  <label htmlFor="mfaCode" className="input-label">
                    Authentication Code
                  </label>
                  <input
                    id="mfaCode"
                    type="text"
                    autoComplete="one-time-code"
                    autoFocus
                    value={mfaCode}
                    onChange={(e) => setMfaCode(e.target.value)}
                    placeholder="123456 or Recovery Code"
                    className="w-full text-center text-xl font-mono py-3 rounded-xl border border-border bg-background text-text focus:border-primary focus:outline-hidden"
                  />
                </div>

                {errors.form && (
                  <div
                    className="p-4 rounded-xl bg-error/10 border border-error/20 animate-slide-down"
                    role="alert"
                  >
                    <p className="text-sm text-error">{errors.form}</p>
                  </div>
                )}

                <button
                  type="submit"
                  disabled={submitting || mfaCode.trim().length < 6}
                  className="w-full btn-primary flex items-center justify-center gap-2 py-3.5 text-base disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {submitting ? 'Verifying code...' : 'Verify & Sign in'}
                </button>

                <div className="text-center pt-2">
                  <button
                    type="button"
                    onClick={() => {
                      setMfaChallenge(null);
                      setMfaCode('');
                      setErrors({});
                    }}
                    className="text-xs text-text-muted hover:text-text underline"
                  >
                    ← Back to standard sign in
                  </button>
                </div>
              </form>
            ) : (
              <>
                <form
                  onSubmit={onSubmit}
                  action="#"
                  method="post"
                  data-hydrated={hydrated ? 'true' : 'false'}
                  className="space-y-4"
                  suppressHydrationWarning
                >
                  {/* Email field */}
                  <div className="space-y-2">
                    <label htmlFor="email" className="input-label">
                      Email
                    </label>
                    <div className="relative">
                      <input
                        id="email"
                        name="email"
                        type="email"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        onFocus={() => setFocusedField('email')}
                        onBlur={() => setFocusedField(null)}
                        placeholder="you@example.com"
                        autoComplete="email"
                        suppressHydrationWarning
                        aria-invalid={errors.email ? true : undefined}
                        aria-describedby={errors.email ? 'email-error' : undefined}
                        className={`input-field ${
                          errors.email ? 'input-error' : ''
                        } ${focusedField === 'email' ? 'ring-2 ring-primary/20 border-primary' : ''}`}
                      />
                      {focusedField === 'email' && !errors.email && (
                        <div className="absolute inset-0 rounded-xl ring-2 ring-primary/20 pointer-events-none" />
                      )}
                    </div>
                    {errors.email && (
                      <p
                        id="email-error"
                        className="text-sm text-error flex items-center gap-1.5 animate-slide-down"
                      >
                        <svg
                          className="w-4 h-4"
                          fill="currentColor"
                          viewBox="0 0 20 20"
                          aria-hidden="true"
                        >
                          <path
                            fillRule="evenodd"
                            d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7 4a1 1 0 11-2 0 1 1 0 012 0zm-1-9a1 1 0 00-1 1v4a1 1 0 102 0V6a1 1 0 00-1-1z"
                            clipRule="evenodd"
                          />
                        </svg>
                        {errors.email}
                      </p>
                    )}
                  </div>

                  {/* Password field */}
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <label htmlFor="password" className="input-label">
                        Password
                      </label>
                      <Link
                        href="/forgot-password"
                        className="text-xs text-primary-400 hover:text-primary-300 transition-colors"
                      >
                        Forgot password?
                      </Link>
                    </div>
                    <div className="relative">
                      <input
                        id="password"
                        name="password"
                        type="password"
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        onFocus={() => setFocusedField('password')}
                        onBlur={() => setFocusedField(null)}
                        placeholder="Enter your password"
                        autoComplete="current-password"
                        suppressHydrationWarning
                        aria-invalid={errors.password ? true : undefined}
                        aria-describedby={errors.password ? 'password-error' : undefined}
                        className={`input-field ${
                          errors.password ? 'input-error' : ''
                        } ${focusedField === 'password' ? 'ring-2 ring-primary/20 border-primary' : ''}`}
                      />
                      {focusedField === 'password' && !errors.password && (
                        <div className="absolute inset-0 rounded-xl ring-2 ring-primary/20 pointer-events-none" />
                      )}
                    </div>
                    {errors.password && (
                      <p
                        id="password-error"
                        className="text-sm text-error flex items-center gap-1.5 animate-slide-down"
                      >
                        <svg
                          className="w-4 h-4"
                          fill="currentColor"
                          viewBox="0 0 20 20"
                          aria-hidden="true"
                        >
                          <path
                            fillRule="evenodd"
                            d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7 4a1 1 0 11-2 0 1 1 0 012 0zm-1-9a1 1 0 00-1 1v4a1 1 0 102 0V6a1 1 0 00-1-1z"
                            clipRule="evenodd"
                          />
                        </svg>
                        {errors.password}
                      </p>
                    )}
                  </div>

                  {/* Form error */}
                  {errors.form && (
                    <div
                      className="p-4 rounded-xl bg-error/10 border border-error/20 animate-slide-down"
                      role="alert"
                    >
                      <p className="text-sm text-error flex items-center gap-2">
                        <svg
                          className="w-4 h-4 shrink-0"
                          fill="currentColor"
                          viewBox="0 0 20 20"
                          aria-hidden="true"
                        >
                          <path
                            fillRule="evenodd"
                            d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7 4a1 1 0 11-2 0 1 1 0 012 0zm-1-9a1 1 0 00-1 1v4a1 1 0 102 0V6a1 1 0 00-1-1z"
                            clipRule="evenodd"
                          />
                        </svg>
                        {errors.form}
                      </p>
                    </div>
                  )}

                  {/* Submit button */}
                  <button
                    type="submit"
                    disabled={submitting}
                    suppressHydrationWarning
                    className="w-full btn-primary flex items-center justify-center gap-2 py-3.5 text-base disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    {submitting ? (
                      <>
                        <svg
                          className="animate-spin h-5 w-5"
                          viewBox="0 0 24 24"
                          fill="none"
                          aria-hidden="true"
                        >
                          <circle
                            className="opacity-25"
                            cx="12"
                            cy="12"
                            r="10"
                            stroke="currentColor"
                            strokeWidth="4"
                          />
                          <path
                            className="opacity-75"
                            fill="currentColor"
                            d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                          />
                        </svg>
                        Signing in...
                      </>
                    ) : (
                      'Sign in'
                    )}
                  </button>
                </form>

                {DEMO_MODE && (
                  <div className="mt-4 rounded-lg border border-border bg-surface-50 px-4 py-3 text-sm">
                    <p className="font-semibold text-text">Demo account (seeded locally)</p>
                    <p className="mt-1 break-all text-text-secondary">
                      {DEMO_EMAIL} / {DEMO_PASSWORD}
                    </p>
                    <button
                      type="button"
                      onClick={() => {
                        setEmail(DEMO_EMAIL);
                        setPassword(DEMO_PASSWORD);
                      }}
                      className="mt-2 font-medium text-primary-400 underline-offset-4 hover:underline"
                    >
                      Use demo account
                    </button>
                  </div>
                )}

                {!DEMO_MODE && (
                  <>
                    {/* Divider */}
                    <div className="relative my-4 sm:my-5">
                      <div className="absolute inset-0 flex items-center">
                        <div className="w-full border-t border-border" />
                      </div>
                      <div className="relative flex justify-center text-xs">
                        <span className="px-3 bg-surface-50 text-text-dim">or continue with</span>
                      </div>
                    </div>

                    {/* Social login buttons */}
                    <div className="grid grid-cols-2 gap-3">
                      <button
                        type="button"
                        onClick={() => handleSSO('google')}
                        suppressHydrationWarning
                        className="btn-secondary flex items-center justify-center gap-2 py-2"
                        aria-label="Continue with Google"
                      >
                        <svg
                          className="w-4 h-4"
                          viewBox="0 0 24 24"
                          fill="currentColor"
                          aria-hidden="true"
                        >
                          <path
                            d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"
                            fill="#4285F4"
                          />
                          <path
                            d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"
                            fill="#34A853"
                          />
                          <path
                            d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z"
                            fill="#FBBC05"
                          />
                          <path
                            d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"
                            fill="#EA4335"
                          />
                        </svg>
                        Google
                      </button>
                      <button
                        type="button"
                        onClick={() => handleSSO('microsoft')}
                        suppressHydrationWarning
                        className="btn-secondary flex items-center justify-center gap-2 py-2"
                        aria-label="Continue with Microsoft"
                      >
                        <svg
                          className="w-4 h-4"
                          viewBox="0 0 24 24"
                          fill="currentColor"
                          aria-hidden="true"
                        >
                          <path d="M11.4 24H0V12.6h11.4V24zM24 24H12.6V12.6H24V24zM11.4 11.4H0V0h11.4v11.4zM24 11.4H12.6V0H24v11.4z" />
                        </svg>
                        Microsoft
                      </button>
                    </div>
                    <p className="text-[11px] text-text-dim text-center mt-2">
                      Enterprise Single Sign-On (Google, Microsoft).
                    </p>
                  </>
                )}
              </>
            )}
          </div>

          {/* Sign up link */}
          <p className="mt-4 sm:mt-5 text-center text-sm text-text-muted">
            Don&apos;t have an account?{' '}
            <Link
              href="/signup"
              className="text-primary-400 hover:text-primary-300 font-semibold transition-colors"
            >
              Create account
            </Link>
          </p>

          {/* Footer */}
          <p className="mt-3 text-center text-xs text-text-dim">
            By signing in, you agree to our{' '}
            <Link href="/terms" className="hover:text-text-muted transition-colors">
              Terms
            </Link>{' '}
            and{' '}
            <Link href="/privacy" className="hover:text-text-muted transition-colors">
              Privacy Policy
            </Link>
          </p>
        </div>
      </div>
    </div>
  );
}

export default function LoginPage() {
  return <LoginForm />;
}
