'use client';

import React, { useState } from 'react';
import useSWR from 'swr';
import { RefreshCwIcon } from '@vaeloom/ui-kit';
import { api } from '@/lib/api';

export interface ProactiveProposal {
  id: string;
  triggerType: string;
  title: string;
  summary: string;
  proposedAction: string;
  actionPayload: Record<string, unknown>;
  urgency: string;
  status: string;
  relevanceScore: number;
  scheduledFor?: string | null;
  dismissedReason?: string | null;
  createdAt: string;
}

interface AnticipationFeedProps {
  workspaceId: string;
}

function getUrgencyBadge(urgency: string) {
  switch (urgency.toUpperCase()) {
    case 'HIGH':
      return (
        <span className="text-xs font-medium px-2 py-0.5 rounded-md border bg-error/10 text-error-fg border-error/25">
          High
        </span>
      );
    case 'MEDIUM':
      return (
        <span className="text-xs font-medium px-2 py-0.5 rounded-md border bg-warning/10 text-warning-fg border-warning/25">
          Medium
        </span>
      );
    default:
      return (
        <span className="text-xs font-medium px-2 py-0.5 rounded-md border bg-info/10 text-info-fg border-info/25">
          Low
        </span>
      );
  }
}

function getTriggerLabel(type: string) {
  switch (type) {
    case 'UPCOMING_EVENT':
      return 'Calendar';
    case 'APPLICATION_DEADLINE':
      return 'Application';
    case 'COMMITMENT_GAP':
      return 'Memory';
    default:
      return 'Suggestion';
  }
}

export function AnticipationFeed({ workspaceId }: AnticipationFeedProps) {
  const [isScanning, setIsScanning] = useState(false);
  const [actionInProgress, setActionInProgress] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null);

  const endpoint = workspaceId
    ? `/anticipation/proposals?workspace_id=${workspaceId}&status=PENDING`
    : null;

  const { data, error, mutate, isLoading } = useSWR<{
    proposals: ProactiveProposal[];
    total: number;
  }>(endpoint, () => api.anticipation.listProposals(workspaceId, 'PENDING'), {
    revalidateOnFocus: false,
    dedupingInterval: 30000,
  });

  const proposals = data?.proposals ?? [];

  const handleScan = async () => {
    try {
      setIsScanning(true);
      setFeedback(null);
      const res = await api.anticipation.scan(workspaceId);
      await mutate();
      setFeedback({
        kind: 'ok',
        text: `Checked calendar, applications, and notes (${res.total} pending).`,
      });
      window.setTimeout(() => setFeedback(null), 5000);
    } catch {
      setFeedback({ kind: 'error', text: 'Could not check for updates. Please try again.' });
    } finally {
      setIsScanning(false);
    }
  };

  const handleAccept = async (proposalId: string) => {
    try {
      setActionInProgress(proposalId);
      setFeedback(null);
      await api.anticipation.acceptProposal(workspaceId, proposalId);
      await mutate();
      setFeedback({
        kind: 'ok',
        text: 'Approval recorded. Follow up manually — no automatic action runs yet.',
      });
      window.setTimeout(() => setFeedback(null), 6000);
    } catch {
      setFeedback({ kind: 'error', text: 'Could not approve suggestion. Please try again.' });
    } finally {
      setActionInProgress(null);
    }
  };

  const handleDismiss = async (proposalId: string) => {
    try {
      setActionInProgress(proposalId);
      setFeedback(null);
      await api.anticipation.dismissProposal(
        workspaceId,
        proposalId,
        'Dismissed by user from dashboard',
      );
      await mutate();
    } catch {
      setFeedback({ kind: 'error', text: 'Could not dismiss suggestion. Please try again.' });
    } finally {
      setActionInProgress(null);
    }
  };

  return (
    <section
      aria-label="Suggested next steps"
      className="rounded-xl border border-border bg-surface p-5 shadow-card"
      data-testid="anticipation-feed"
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between pb-3 border-b border-border-subtle">
        <div className="min-w-0">
          <h2 className="text-base font-semibold text-text">Suggested next steps</h2>
          <p className="text-xs text-text-muted mt-0.5">
            Drafts from your calendar, applications, and notes. Nothing runs without your approval.
          </p>
        </div>

        <button
          type="button"
          onClick={handleScan}
          disabled={isScanning}
          className="btn-secondary btn-sm shrink-0 gap-1.5 self-start sm:self-center"
        >
          <RefreshCwIcon size={14} className={isScanning ? 'animate-spin' : ''} />
          {isScanning ? 'Checking…' : 'Check for updates'}
        </button>
      </div>

      {feedback && (
        <p
          role={feedback.kind === 'error' ? 'alert' : 'status'}
          className={`mt-3 text-xs ${
            feedback.kind === 'error' ? 'text-error-fg' : 'text-text-secondary'
          }`}
        >
          {feedback.text}
        </p>
      )}

      <div className="pt-3">
        {isLoading ? (
          <div className="space-y-2.5">
            <div className="h-12 rounded-lg bg-surface-200 animate-pulse" />
            <div className="h-12 rounded-lg bg-surface-200 animate-pulse" />
          </div>
        ) : error ? (
          <div role="alert" className="flex items-center gap-3 py-2">
            <p className="text-xs text-error-fg">Could not load suggested next steps.</p>
            <button
              type="button"
              onClick={() => void mutate()}
              className="text-xs text-text underline underline-offset-2 hover:opacity-80"
            >
              Retry
            </button>
          </div>
        ) : proposals.length === 0 ? (
          <p className="text-xs text-text-muted py-1">No pending suggestions right now.</p>
        ) : (
          <ul className="divide-y divide-border-subtle">
            {proposals.map((prop) => {
              const inAction = actionInProgress === prop.id;
              return (
                <li
                  key={prop.id}
                  className="py-3 first:pt-1 last:pb-0 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      {getUrgencyBadge(prop.urgency)}
                      <span className="text-xs text-text-muted">
                        {getTriggerLabel(prop.triggerType)}
                      </span>
                      <span className="text-xs text-text-dim tabular-nums">
                        {Math.round(prop.relevanceScore * 100)}% match
                      </span>
                    </div>
                    <h3 className="text-sm font-medium text-text leading-snug">{prop.title}</h3>
                    <p className="text-xs text-text-secondary leading-relaxed line-clamp-2">
                      {prop.summary}
                    </p>
                  </div>

                  <div className="flex items-center gap-2 shrink-0 self-start sm:self-center">
                    <button
                      type="button"
                      onClick={() => handleDismiss(prop.id)}
                      disabled={inAction}
                      className="btn-ghost btn-sm min-h-[36px] sm:min-h-0"
                    >
                      Dismiss
                    </button>
                    <button
                      type="button"
                      onClick={() => handleAccept(prop.id)}
                      disabled={inAction}
                      className="btn-primary btn-sm min-h-[36px] sm:min-h-0"
                    >
                      {inAction ? 'Approving…' : 'Approve'}
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}
