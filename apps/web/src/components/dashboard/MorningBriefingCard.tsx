'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import useSWR from 'swr';
import { AlertTriangleIcon, CheckIcon, RefreshCwIcon } from '@vaeloom/ui-kit';
import { request } from '@/lib/api';

export interface MicroLearningNudge {
  title: string;
  concept: string;
  actionableTakeaway: string;
  estimatedReadSeconds: number;
}

export interface CommitmentAudit {
  commitment: string;
  status: 'FULFILLED' | 'PARTIAL' | 'UNFULFILLED';
  evidence?: string;
}

export interface RealityGapAnalysis {
  alignmentScore: number;
  discrepancyScore: number;
  totalCommitments: number;
  fulfilledCount: number;
  commitments: CommitmentAudit[];
  behavioralInsights: string[];
  frictionRecommendation: string;
}

export interface MorningBriefing {
  briefingDate: string;
  topPriorities: string[];
  realityGap: RealityGapAnalysis;
  resolvedFriction: string[];
  openFriction: string[];
  microLearning: MicroLearningNudge | null;
  createdAt: string;
}

interface MorningBriefingCardProps {
  workspaceId: string;
}

export function MorningBriefingCard({ workspaceId }: MorningBriefingCardProps) {
  const [isRunningCycle, setIsRunningCycle] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null);

  const endpoint = workspaceId ? `/cognition/briefing/today?workspace_id=${workspaceId}` : null;

  const {
    data: briefing,
    error,
    mutate,
    isLoading,
  } = useSWR<MorningBriefing>(endpoint, (url: string) => request<MorningBriefing>(url), {
    revalidateOnFocus: false,
    dedupingInterval: 60000,
  });

  const handleRunCycle = async () => {
    try {
      setIsRunningCycle(true);
      setFeedback(null);
      await request('/cognition/overnight/run', {
        method: 'POST',
        body: JSON.stringify({ workspace_id: workspaceId }),
      });
      await mutate();
      setFeedback({ kind: 'ok', text: 'Briefing updated.' });
      window.setTimeout(() => setFeedback(null), 4000);
    } catch {
      setFeedback({ kind: 'error', text: 'Could not refresh briefing. Please try again.' });
    } finally {
      setIsRunningCycle(false);
    }
  };

  if (isLoading) {
    return (
      <section
        aria-label="Today's briefing loading"
        className="rounded-xl border border-border bg-surface p-5 space-y-3"
      >
        <div className="h-4 w-40 rounded bg-surface-200 animate-pulse" />
        <div className="h-3 w-full max-w-md rounded bg-surface-200 animate-pulse" />
        <div className="h-3 w-full max-w-sm rounded bg-surface-200 animate-pulse" />
      </section>
    );
  }

  if (
    error ||
    !briefing ||
    typeof briefing !== 'object' ||
    Array.isArray(briefing) ||
    !briefing.briefingDate
  ) {
    return (
      <section
        aria-label="Today's briefing"
        className="rounded-xl border border-border bg-surface px-5 py-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between"
      >
        <div>
          <h2 className="text-sm font-semibold text-text">Today&apos;s briefing</h2>
          <p className="text-xs text-text-muted mt-0.5">
            {error
              ? 'Could not load today’s briefing right now.'
              : 'No briefing has been compiled for today yet.'}
          </p>
          {feedback?.kind === 'error' && (
            <p role="alert" className="text-xs text-error-fg mt-1">
              {feedback.text}
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={handleRunCycle}
          disabled={isRunningCycle}
          className="btn-secondary btn-sm shrink-0 gap-1.5"
        >
          <RefreshCwIcon size={14} className={isRunningCycle ? 'animate-spin' : ''} />
          {isRunningCycle ? 'Refreshing…' : 'Generate briefing'}
        </button>
      </section>
    );
  }

  const topPriorities = Array.isArray(briefing.topPriorities) ? briefing.topPriorities : [];
  const openFriction = Array.isArray(briefing.openFriction) ? briefing.openFriction : [];
  const resolvedFriction = Array.isArray(briefing.resolvedFriction)
    ? briefing.resolvedFriction
    : [];
  const totalCommitments = briefing.realityGap?.totalCommitments ?? 0;
  const isEmptyBriefing =
    topPriorities.length === 0 &&
    totalCommitments === 0 &&
    !briefing.microLearning &&
    openFriction.length === 0 &&
    resolvedFriction.length === 0;

  if (isEmptyBriefing) {
    return (
      <section
        aria-label="Today's briefing"
        className="rounded-xl border border-border bg-surface px-5 py-4 shadow-card flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between"
      >
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold text-text">Today&apos;s briefing</h2>
            <span className="text-xs text-text-dim tabular-nums">{briefing.briefingDate}</span>
          </div>
          <p className="text-xs text-text-muted mt-1">
            No workspace activity or commitments recorded yet. Add a document, start a chat, or log
            priorities in{' '}
            <Link
              href={`/workspace/${workspaceId}/memory/scale`}
              className="text-text underline underline-offset-2 hover:opacity-80"
            >
              Memory Rollups
            </Link>{' '}
            to generate your daily briefing.
          </p>
          {feedback && (
            <p
              role={feedback.kind === 'error' ? 'alert' : 'status'}
              className={`text-xs mt-1 ${
                feedback.kind === 'error' ? 'text-error-fg' : 'text-success-fg'
              }`}
            >
              {feedback.text}
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={handleRunCycle}
          disabled={isRunningCycle}
          className="btn-secondary btn-sm shrink-0 gap-1.5 self-start sm:self-center"
        >
          <RefreshCwIcon size={14} className={isRunningCycle ? 'animate-spin' : ''} />
          {isRunningCycle ? 'Refreshing…' : 'Refresh briefing'}
        </button>
      </section>
    );
  }

  const alignmentPct =
    totalCommitments > 0 ? Math.round((briefing.realityGap?.alignmentScore ?? 0) * 100) : null;
  const statusTone =
    alignmentPct === null
      ? 'none'
      : alignmentPct >= 75
        ? 'aligned'
        : alignmentPct >= 50
          ? 'moderate'
          : 'attention';

  return (
    <section
      aria-label="Today's briefing"
      className="rounded-xl border border-border bg-surface p-5 shadow-card"
    >
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3 pb-4 border-b border-border-subtle">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold text-text">Today&apos;s briefing</h2>
            <span className="text-xs text-text-dim tabular-nums">{briefing.briefingDate}</span>
          </div>
          <p className="text-xs text-text-muted mt-0.5">
            Summary of open priorities and recent follow-through.
          </p>
        </div>

        <div className="flex items-center gap-2.5 shrink-0">
          {feedback && (
            <span
              role={feedback.kind === 'error' ? 'alert' : 'status'}
              className={`text-xs ${
                feedback.kind === 'error' ? 'text-error-fg' : 'text-success-fg'
              }`}
            >
              {feedback.text}
            </span>
          )}
          <button
            type="button"
            onClick={handleRunCycle}
            disabled={isRunningCycle}
            className="btn-secondary btn-sm gap-1.5"
          >
            <RefreshCwIcon size={14} className={isRunningCycle ? 'animate-spin' : ''} />
            {isRunningCycle ? 'Refreshing…' : 'Refresh briefing'}
          </button>
        </div>
      </div>

      {/* Flattened two-column layout — hairline divider instead of nested cards */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 pt-4">
        <div className="lg:col-span-2 space-y-5">
          <div>
            <div className="flex items-center justify-between gap-2 mb-2">
              <h3 className="text-xs font-medium text-text-muted">Priorities</h3>
              <span className="text-xs text-text-dim">Read-only summary</span>
            </div>
            {topPriorities.length === 0 ? (
              <p className="text-xs text-text-muted">No priorities captured for today.</p>
            ) : (
              <ul className="divide-y divide-border-subtle border-y border-border-subtle">
                {topPriorities.map((priority, idx) => (
                  <li key={idx} className="flex items-start gap-2.5 py-2.5 text-sm text-text">
                    <span className="font-mono text-xs text-text-dim tabular-nums mt-0.5 shrink-0">
                      {String(idx + 1).padStart(2, '0')}
                    </span>
                    <span className="leading-snug">{priority}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {briefing.microLearning && (
            <div className="border-l-2 border-domain-ops pl-3.5 space-y-1">
              <div className="flex flex-wrap items-center gap-2 text-xs text-text-muted">
                <span className="font-medium">Daily note</span>
                <span className="tabular-nums text-text-dim">
                  {briefing.microLearning.estimatedReadSeconds}s read
                </span>
              </div>
              <h3 className="text-sm font-medium text-text">{briefing.microLearning.title}</h3>
              <p className="text-xs text-text-secondary leading-relaxed">
                {briefing.microLearning.concept}
              </p>
              {briefing.microLearning.actionableTakeaway && (
                <p className="text-xs text-text pt-0.5">
                  <span className="font-medium text-text-muted">Takeaway: </span>
                  {briefing.microLearning.actionableTakeaway}
                </p>
              )}
            </div>
          )}
        </div>

        <div className="space-y-4 lg:border-l lg:border-border-subtle lg:pl-6">
          <div className="space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-medium text-text-muted">Follow-through</h3>
              <span
                className={`text-xs font-medium px-2 py-0.5 rounded-md border ${
                  statusTone === 'none'
                    ? 'bg-surface-200 text-text-secondary border-border'
                    : statusTone === 'aligned'
                      ? 'bg-success/10 text-success-fg border-success/25'
                      : statusTone === 'moderate'
                        ? 'bg-warning/10 text-warning-fg border-warning/25'
                        : 'bg-error/10 text-error-fg border-error/25'
                }`}
              >
                {statusTone === 'none'
                  ? 'No commitments'
                  : statusTone === 'aligned'
                    ? 'On track'
                    : statusTone === 'moderate'
                      ? 'Needs review'
                      : 'Needs attention'}
              </span>
            </div>

            {alignmentPct === null ? (
              <p className="text-xs text-text-muted">
                No commitments recorded for this window yet.
              </p>
            ) : (
              <>
                <div className="flex items-baseline gap-2">
                  <span className="text-2xl font-sans font-semibold text-text tabular-nums tracking-tight">
                    {alignmentPct}%
                  </span>
                  <span className="text-xs text-text-muted">commitments completed</span>
                </div>

                <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-200">
                  <div
                    className={`h-full origin-left rounded-full transition-transform duration-300 ${
                      statusTone === 'aligned'
                        ? 'bg-success'
                        : statusTone === 'moderate'
                          ? 'bg-warning'
                          : 'bg-error'
                    }`}
                    style={{
                      transform: `scaleX(${Math.max(0, Math.min(1, alignmentPct / 100))})`,
                    }}
                  />
                </div>
              </>
            )}

            {briefing.realityGap?.frictionRecommendation && (
              <p className="text-xs text-text-secondary leading-relaxed">
                {briefing.realityGap.frictionRecommendation}
              </p>
            )}

            {totalCommitments > 0 && (
              <p className="text-xs text-text-dim tabular-nums">
                Completed {briefing.realityGap?.fulfilledCount ?? 0} of {totalCommitments}{' '}
                commitments
              </p>
            )}
          </div>

          {resolvedFriction.length > 0 && (
            <div className="pt-3 border-t border-border-subtle space-y-1.5">
              <h3 className="text-xs font-medium text-text-muted">Activity indexed</h3>
              {resolvedFriction.slice(0, 2).map((res, idx) => (
                <p key={`r-${idx}`} className="flex items-center gap-1.5 text-xs text-success-fg">
                  <CheckIcon size={12} className="shrink-0" />
                  <span className="truncate">{res}</span>
                </p>
              ))}
            </div>
          )}

          {openFriction.length > 0 && (
            <div className="pt-3 border-t border-border-subtle space-y-1.5">
              <h3 className="text-xs font-medium text-text-muted">Blockers</h3>
              {openFriction.slice(0, 2).map((fric, idx) => (
                <p key={`o-${idx}`} className="flex items-center gap-1.5 text-xs text-warning-fg">
                  <AlertTriangleIcon size={12} className="shrink-0" />
                  <span className="truncate">{fric}</span>
                </p>
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
