'use client';

import React, { useCallback, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import {
  Card,
  Badge,
  Button,
  BuildingIcon,
  CheckIcon,
  AlertCircleIcon,
  Spinner,
} from '@vaeloom/ui-kit';
import { workspaceApi, ApiError } from '@/lib/api-client';
import { useAuth } from '@/hooks/useAuth';

type InviteState = 'idle' | 'accepting' | 'accepted' | 'error';

/**
 * Workspace invitation acceptance.
 *
 * This is the workspace-level invitation, not the organization-level one:
 * `/invite/[token]` accepts ORGANIZATION invitations through
 * `POST /organizations/invitations/{token}/accept`, while a workspace
 * invitation is accepted through
 * `POST /workspaces/invitations/{token}/accept`. The two are different
 * resources with different endpoints, so they have different pages.
 *
 * Invitation details (workspace name, assigned role) are intentionally NOT
 * rendered before acceptance. There is no endpoint that resolves a raw token
 * to a previewable invitation, so any such detail shown here would be
 * fabricated. The server is the only authority on whether a token is valid,
 * unexpired, unrevoked, and addressed to the signed-in account.
 *
 * A caller without an account is offered signup WITH the token: presenting a
 * valid invitation token at signup is itself the acceptance, and the account
 * is provisioned inside the inviting tenant instead of a personal one.
 */
export default function WorkspaceInvitePage() {
  const params = useParams();
  const router = useRouter();
  const { isAuthenticated, loading: authLoading } = useAuth();

  const token = typeof params?.['token'] === 'string' ? params['token'] : '';

  const [state, setState] = useState<InviteState>('idle');
  const [errorDetail, setErrorDetail] = useState<string | null>(null);

  const handleAccept = useCallback(async () => {
    if (!token) {
      setState('error');
      setErrorDetail(
        'This link is missing its invitation token. Ask the administrator who invited you to send a new link.',
      );
      return;
    }
    setState('accepting');
    setErrorDetail(null);
    try {
      const result = await workspaceApi.acceptInvitation(token);
      setState('accepted');
      router.push(`/workspace/${result.workspace_id}`);
    } catch (err) {
      setState('error');
      const status = err instanceof ApiError ? err.status : undefined;
      if (status === 400) {
        setErrorDetail(
          'This invitation is invalid, expired, or has already been used. Ask an administrator to send a new invitation.',
        );
      } else if (status === 401) {
        setErrorDetail('Your session expired. Sign in again to accept this invitation.');
      } else if (status === 403) {
        setErrorDetail(
          'This invitation belongs to a different account or tenant. Sign in with the invited email address, or create an account with that address to join.',
        );
      } else if (status === 404) {
        setErrorDetail(
          'This invitation could not be found. Ask an administrator to send a new invitation.',
        );
      } else {
        setErrorDetail(
          'We could not reach the server to accept this invitation. Check your connection and try again.',
        );
      }
    }
  }, [token, router]);

  const encodedToken = encodeURIComponent(token);
  const signUpHref = `/signup?invitation_token=${encodedToken}`;
  const signInHref = `/login?redirect=${encodeURIComponent(`/invite-workspace/${encodedToken}`)}`;

  return (
    <div className="min-h-screen min-h-[100dvh] flex flex-col items-center justify-center bg-background px-4 py-12 overflow-y-auto overscroll-y-contain">
      <Card className="w-full max-w-lg p-8 text-center space-y-6 border-border-strong shadow-xl my-auto">
        <div className="mx-auto w-16 h-16 rounded-full bg-action/10 flex items-center justify-center text-action">
          <BuildingIcon size={32} />
        </div>

        <div className="space-y-2">
          <Badge variant="primary" size="sm">
            WORKSPACE INVITATION
          </Badge>
          <h1 className="text-2xl sm:text-3xl font-display font-medium text-text">
            You have been invited to a Vaeloom workspace
          </h1>
          <p className="text-xs sm:text-sm text-text-secondary leading-relaxed">
            Accepting will add your account to the workspace at the role chosen by the
            administrator. The server verifies the invitation before granting access.
          </p>
        </div>

        <div
          className="p-4 rounded-xl bg-surface-100 border border-border-subtle text-left space-y-2.5 text-xs"
          aria-live="polite"
        >
          <p className="text-text-muted">
            The workspace name and your assigned role are shown after acceptance. They are not
            displayed beforehand because the server has not yet validated this link.
          </p>
        </div>

        {state === 'error' && errorDetail && (
          <div
            role="alert"
            className="p-4 rounded-lg bg-error/10 border border-error/30 text-error text-xs font-semibold flex items-start justify-center gap-2 text-left"
          >
            <AlertCircleIcon size={16} className="mt-0.5 shrink-0" />
            <span>{errorDetail}</span>
          </div>
        )}

        {state === 'accepted' ? (
          <div
            role="status"
            className="p-4 rounded-lg bg-success/10 border border-success/30 text-success text-xs font-semibold flex items-center justify-center gap-2"
          >
            <CheckIcon size={16} /> Invitation accepted. Taking you to your workspace...
          </div>
        ) : authLoading ? (
          <div className="flex items-center justify-center gap-2 py-2 text-text-muted text-sm">
            <Spinner size="sm" /> Checking your session...
          </div>
        ) : isAuthenticated ? (
          <div className="flex flex-col sm:flex-row items-center gap-3 pt-2">
            <Button
              variant="primary"
              className="w-full"
              onClick={handleAccept}
              disabled={state === 'accepting'}
            >
              <span className="flex items-center justify-center gap-1.5">
                {state === 'accepting' ? <Spinner size="sm" /> : <CheckIcon size={14} />}
                {state === 'accepting' ? 'Accepting...' : 'Accept Invitation'}
              </span>
            </Button>
            <Link href="/workspace" className="w-full sm:w-auto">
              <Button variant="outline" className="w-full sm:w-auto">
                Not now
              </Button>
            </Link>
          </div>
        ) : (
          <div className="flex flex-col sm:flex-row items-center gap-3 pt-2">
            <Link href={signUpHref} className="w-full sm:w-auto">
              <Button variant="primary" className="w-full sm:w-auto">
                Create account to join
              </Button>
            </Link>
            <Link href={signInHref} className="w-full sm:w-auto">
              <Button variant="outline" className="w-full sm:w-auto">
                Sign in to accept
              </Button>
            </Link>
          </div>
        )}

        <div className="text-2xs font-mono text-text-muted pt-2 border-t border-border-subtle">
          Invitation reference:{' '}
          <code className="bg-surface-200 px-1 py-0.5 rounded">
            {token ? `${token.slice(0, 8)}...` : 'missing'}
          </code>
        </div>
      </Card>
    </div>
  );
}
