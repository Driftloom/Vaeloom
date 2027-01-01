'use client';

import React from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import useSWR from 'swr';
import {
  AlertCircleIcon,
  BrainIcon,
  CalendarIcon,
  ChevronRightIcon,
  ClockIcon,
  UsersIcon,
} from '@vaeloom/ui-kit';
import type { Agent, Event, Memory, PaginatedResponse } from '@vaeloom/shared-types';
import { useWorkspace } from '../../../hooks/useWorkspace';
import { api } from '../../../lib/api';
import { approvalApi } from '@/lib/api-client';
import { PageHeader } from '@/components/shared/Page';
import { OnboardingChecklist } from '@/components/onboarding/OnboardingChecklist';
import { MorningBriefingCard } from '@/components/dashboard/MorningBriefingCard';
import { AnticipationFeed } from '@/components/dashboard/AnticipationFeed';

function formatRelativeTime(iso: string): string {
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return 'Just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  if (days < 7) return `${days}d ago`;
  return new Date(iso).toLocaleDateString();
}

function formatDeadlineDate(iso: string): string {
  const now = Date.now();
  const target = new Date(iso).getTime();
  const diff = target - now;
  if (diff < 0) return 'Overdue';
  const days = Math.floor(diff / 86400000);
  if (days === 0) return 'Today';
  if (days === 1) return 'Tomorrow';
  if (days < 7) return `In ${days} days`;
  return new Date(iso).toLocaleDateString();
}

function formatEventLabel(type: string): string {
  const clean = type.replace(/_/g, ' ').trim();
  if (!clean) return 'Event';
  return clean.charAt(0).toUpperCase() + clean.slice(1);
}

function getEventCategoryMeta(category?: string): { glyph: string; label: string } {
  if (category === 'agent') return { glyph: 'A', label: 'Agent event' };
  if (category === 'memory') return { glyph: 'M', label: 'Memory event' };
  return { glyph: 'E', label: 'Workspace event' };
}

type DeadlineEvent = Event & {
  payload: { deadline?: string; title?: string; description?: string };
};

function isDeadlineEvent(e: Event): e is DeadlineEvent {
  const deadline = (e.payload as Record<string, unknown>)?.['deadline'];
  return typeof deadline === 'string' && !!deadline;
}

export default function DashboardPage() {
  const params = useParams();
  const workspaceId = params?.['workspaceId'] as string | undefined;

  const { workspace, isLoading: wsLoading } = useWorkspace(workspaceId);
  const {
    data: agents,
    error: agentsError,
    mutate: mutateAgents,
  } = useSWR<Agent[]>(workspaceId ? `/workspaces/${workspaceId}/agents` : null, () =>
    api.request<Agent[]>(`/workspaces/${workspaceId}/agents`),
  );
  const {
    data: memories,
    error: memoriesError,
    mutate: mutateMemories,
  } = useSWR<Memory[]>(workspaceId ? `/workspaces/${workspaceId}/memories` : null, () =>
    api.request<Memory[]>(`/workspaces/${workspaceId}/memories`),
  );
  const {
    data: eventsRes,
    isLoading: eventsLoading,
    error: eventsError,
    mutate: mutateEvents,
  } = useSWR<Event[] | PaginatedResponse<Event>>(
    workspaceId ? `/events?workspace_id=${workspaceId}` : null,
    () => api.request<Event[] | PaginatedResponse<Event>>(`/events?workspace_id=${workspaceId}`),
  );

  const { data: approvalsRes } = useSWR(
    workspaceId ? `approvals-pending-${workspaceId}` : null,
    () => approvalApi.list({ status: 'PENDING', page: 1, page_size: 5 }),
  );

  const pendingCount = approvalsRes?.total ?? approvalsRes?.items?.length ?? 0;
  const events: Event[] = Array.isArray(eventsRes)
    ? eventsRes
    : ((eventsRes as PaginatedResponse<Event>)?.data ?? []);
  const activityEvents = events.slice(0, 10);
  const nowMs = Date.now();
  const allDeadlineEvents = events.filter(isDeadlineEvent);
  const upcomingDeadlineEvents: DeadlineEvent[] = [];
  let overdueDeadlineCount = 0;
  for (const evt of allDeadlineEvents) {
    const ts = new Date(evt.payload.deadline as string).getTime();
    if (!Number.isFinite(ts)) continue;
    if (ts >= nowMs) upcomingDeadlineEvents.push(evt);
    else overdueDeadlineCount += 1;
  }
  const deadlineEvents = upcomingDeadlineEvents.slice(0, 5);
  const agentCount = agents?.length ?? 0;
  const memoryCount = memories?.length ?? 0;
  const agentsFailed = Boolean(agentsError);
  const memoriesFailed = Boolean(memoriesError);

  if (wsLoading) {
    return (
      <div className="space-y-5 animate-pulse">
        <div className="h-8 w-56 rounded-lg bg-surface-200" />
        <div className="grid grid-cols-3 gap-3 sm:gap-4">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-20 rounded-xl border border-border-subtle bg-surface p-4" />
          ))}
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {[1, 2].map((i) => (
            <div key={i} className="h-56 rounded-xl border border-border-subtle bg-surface" />
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-5" data-testid="workspace-dashboard">
      <PageHeader
        title={workspace?.name ?? 'Dashboard'}
        description={
          agentsFailed || memoriesFailed
            ? 'Some workspace counts could not load. Check the cards below.'
            : agentCount === 0 && memoryCount === 0
              ? 'Upload a document or configure an agent to start building workspace memory.'
              : `${agentCount} ${agentCount === 1 ? 'agent' : 'agents'} configured in this workspace.`
        }
        actions={
          workspaceId ? (
            <Link href={`/workspace/${workspaceId}/documents`} className="btn-secondary btn-sm">
              Documents
            </Link>
          ) : undefined
        }
      />

      {(agentCount === 0 || memoryCount === 0) && <OnboardingChecklist workspaceId={workspaceId} />}

      {pendingCount > 0 && workspaceId && (
        <Link
          href={`/workspace/${workspaceId}/approvals`}
          className="flex items-center justify-between gap-3 rounded-xl border border-border bg-surface px-4 py-3 hover:bg-surface-hover transition-colors border-l-2 border-l-domain-ops"
        >
          <div className="flex items-center gap-3 min-w-0">
            <span className="flex h-7 w-7 items-center justify-center rounded-md bg-surface-200 text-text font-mono text-xs font-semibold tabular-nums shrink-0">
              {pendingCount}
            </span>
            <div className="min-w-0">
              <p className="text-sm font-medium text-text">Pending approvals</p>
              <p className="text-xs text-text-muted truncate">
                Agent suggestions waiting for your review before any action runs.
              </p>
            </div>
          </div>
          <span className="inline-flex items-center gap-1 text-xs font-medium text-text-secondary shrink-0">
            Review
            <ChevronRightIcon size={14} />
          </span>
        </Link>
      )}

      {/* Compact 3-column stat strip — clickable links to source views */}
      <div className="grid grid-cols-3 gap-2.5 sm:gap-4">
        <div className="rounded-xl border border-border bg-surface shadow-card transition-colors hover:bg-surface-hover hover:border-border-strong">
          {agentsFailed ? (
            <div className="px-3.5 py-3 sm:px-4 sm:py-3.5">
              <div className="flex items-center justify-between gap-1 mb-1.5">
                <h2 className="text-xs font-medium text-text-muted truncate">Agents</h2>
                <UsersIcon size={14} className="text-domain-agents shrink-0 hidden sm:block" />
              </div>
              <div className="flex items-center gap-2">
                <p className="text-xs text-error-fg">Unavailable</p>
                <button
                  type="button"
                  onClick={() => void mutateAgents()}
                  className="text-xs text-text underline underline-offset-2 hover:opacity-80"
                >
                  Retry
                </button>
              </div>
            </div>
          ) : (
            <Link
              href={workspaceId ? `/workspace/${workspaceId}/agents` : '/workspace'}
              className="block px-3.5 py-3 sm:px-4 sm:py-3.5 rounded-xl focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
            >
              <div className="flex items-center justify-between gap-1 mb-1.5">
                <h2 className="text-xs font-medium text-text-muted truncate">Agents</h2>
                <UsersIcon size={14} className="text-domain-agents shrink-0 hidden sm:block" />
              </div>
              <p className="metric-number">{agentCount}</p>
            </Link>
          )}
        </div>

        <div className="rounded-xl border border-border bg-surface shadow-card transition-colors hover:bg-surface-hover hover:border-border-strong">
          {memoriesFailed ? (
            <div className="px-3.5 py-3 sm:px-4 sm:py-3.5">
              <div className="flex items-center justify-between gap-1 mb-1.5">
                <h2 className="text-xs font-medium text-text-muted truncate">Memories</h2>
                <BrainIcon size={14} className="text-domain-memory shrink-0 hidden sm:block" />
              </div>
              <div className="flex items-center gap-2">
                <p className="text-xs text-error-fg">Unavailable</p>
                <button
                  type="button"
                  onClick={() => void mutateMemories()}
                  className="text-xs text-text underline underline-offset-2 hover:opacity-80"
                >
                  Retry
                </button>
              </div>
            </div>
          ) : (
            <Link
              href={workspaceId ? `/workspace/${workspaceId}/memory` : '/workspace'}
              className="block px-3.5 py-3 sm:px-4 sm:py-3.5 rounded-xl focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
            >
              <div className="flex items-center justify-between gap-1 mb-1.5">
                <h2 className="text-xs font-medium text-text-muted truncate">Memories</h2>
                <BrainIcon size={14} className="text-domain-memory shrink-0 hidden sm:block" />
              </div>
              <p className="metric-number">{memoryCount}</p>
            </Link>
          )}
        </div>

        <div className="rounded-xl border border-border bg-surface shadow-card transition-colors hover:bg-surface-hover hover:border-border-strong">
          {eventsError ? (
            <div className="px-3.5 py-3 sm:px-4 sm:py-3.5">
              <div className="flex items-center justify-between gap-1 mb-1.5">
                <h2 className="text-xs font-medium text-text-muted truncate">Deadlines</h2>
                <CalendarIcon size={14} className="text-domain-ops shrink-0 hidden sm:block" />
              </div>
              <div className="flex items-center gap-2">
                <p className="text-xs text-error-fg">Unavailable</p>
                <button
                  type="button"
                  onClick={() => void mutateEvents()}
                  className="text-xs text-text underline underline-offset-2 hover:opacity-80"
                >
                  Retry
                </button>
              </div>
            </div>
          ) : (
            <Link
              href={workspaceId ? `/workspace/${workspaceId}/schedule` : '/workspace'}
              className="block px-3.5 py-3 sm:px-4 sm:py-3.5 rounded-xl focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
            >
              <div className="flex items-center justify-between gap-1 mb-1.5">
                <h2 className="text-xs font-medium text-text-muted truncate">Deadlines</h2>
                <CalendarIcon size={14} className="text-domain-ops shrink-0 hidden sm:block" />
              </div>
              <p className="metric-number">{upcomingDeadlineEvents.length}</p>
            </Link>
          )}
        </div>
      </div>

      {/* Primary above-the-fold workbench: Activity & Deadlines */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <section className="rounded-xl border border-border bg-surface p-4 sm:p-5 shadow-card flex flex-col max-h-80">
          <div className="flex items-center justify-between pb-3 mb-2 border-b border-border-subtle">
            <h2 className="text-sm font-semibold text-text flex items-center gap-2">
              <ClockIcon size={14} className="text-text-dim" />
              Recent activity
            </h2>
            {workspaceId && (
              <Link
                href={`/workspace/${workspaceId}/history`}
                className="text-xs text-text-muted hover:text-text transition-colors"
              >
                View all
              </Link>
            )}
          </div>
          <div
            role="region"
            aria-label="Recent activity feed"
            className="flex-1 min-h-0 overflow-y-auto overscroll-y-contain focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent rounded"
          >
            {eventsLoading && (
              <div className="space-y-3 py-2">
                {[1, 2, 3].map((i) => (
                  <div key={i} className="flex gap-3 items-center animate-pulse">
                    <div className="h-5 w-5 rounded bg-surface-200" />
                    <div className="h-3.5 w-44 rounded bg-surface-200" />
                  </div>
                ))}
              </div>
            )}
            {!eventsLoading && eventsError && (
              <div className="flex flex-col items-center justify-center py-4 text-text-muted gap-2">
                <AlertCircleIcon size={18} className="text-error-fg" />
                <p className="text-xs">Could not load activity feed.</p>
                <button
                  type="button"
                  className="text-xs text-text underline underline-offset-2 hover:opacity-80"
                  onClick={() => void mutateEvents()}
                >
                  Retry
                </button>
              </div>
            )}
            {!eventsLoading && !eventsError && activityEvents.length === 0 && (
              <div className="flex items-center justify-between gap-3 py-2 text-xs text-text-muted">
                <span>No recent activity yet.</span>
                {workspaceId && (
                  <Link
                    href={`/workspace/${workspaceId}/chat`}
                    className="text-text font-medium underline underline-offset-2 hover:opacity-80 shrink-0"
                  >
                    Start a chat
                  </Link>
                )}
              </div>
            )}
            {!eventsLoading && !eventsError && activityEvents.length > 0 && (
              <ul className="divide-y divide-border-subtle">
                {activityEvents.map((evt) => {
                  const meta = getEventCategoryMeta(evt.category);
                  return (
                    <li
                      key={evt.id}
                      className="flex items-start justify-between gap-3 py-2.5 text-xs"
                    >
                      <div className="flex items-start gap-2.5 min-w-0">
                        <span
                          title={meta.label}
                          aria-label={meta.label}
                          className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded bg-surface-200 font-mono text-2xs text-text-secondary"
                        >
                          {meta.glyph}
                        </span>
                        <span className="text-text font-medium truncate">
                          {formatEventLabel(evt.type)}
                        </span>
                      </div>
                      <span className="text-text-dim tabular-nums shrink-0">
                        {formatRelativeTime(evt.createdAt)}
                      </span>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </section>

        <section className="rounded-xl border border-border bg-surface p-4 sm:p-5 shadow-card flex flex-col max-h-80">
          <div className="flex items-center justify-between pb-3 mb-2 border-b border-border-subtle">
            <h2 className="text-sm font-semibold text-text flex items-center gap-2">
              <CalendarIcon size={14} className="text-text-dim" />
              Upcoming deadlines
              {overdueDeadlineCount > 0 && (
                <span className="text-xs font-normal text-error-fg tabular-nums">
                  {overdueDeadlineCount} overdue
                </span>
              )}
            </h2>
            {workspaceId && (
              <Link
                href={`/workspace/${workspaceId}/schedule`}
                className="text-xs text-text-muted hover:text-text transition-colors"
              >
                Schedule
              </Link>
            )}
          </div>
          <div
            role="region"
            aria-label="Upcoming deadlines feed"
            className="flex-1 min-h-0 overflow-y-auto overscroll-y-contain focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent rounded"
          >
            {eventsLoading && (
              <div className="space-y-3 py-2">
                {[1, 2].map((i) => (
                  <div key={i} className="h-12 rounded-lg bg-surface-200 animate-pulse" />
                ))}
              </div>
            )}
            {!eventsLoading && eventsError && (
              <div className="flex flex-col items-center justify-center py-4 text-text-muted gap-2">
                <AlertCircleIcon size={18} className="text-error-fg" />
                <p className="text-xs">Could not load deadlines.</p>
                <button
                  type="button"
                  className="text-xs text-text underline underline-offset-2 hover:opacity-80"
                  onClick={() => void mutateEvents()}
                >
                  Retry
                </button>
              </div>
            )}
            {!eventsLoading && !eventsError && deadlineEvents.length === 0 && (
              <div className="flex items-center justify-between gap-3 py-2 text-xs text-text-muted">
                <span>
                  {overdueDeadlineCount > 0
                    ? `No upcoming deadlines (${overdueDeadlineCount} overdue).`
                    : 'No upcoming deadlines.'}
                </span>
                {workspaceId && (
                  <Link
                    href={`/workspace/${workspaceId}/schedule`}
                    className="text-text font-medium underline underline-offset-2 hover:opacity-80 shrink-0"
                  >
                    Add deadline
                  </Link>
                )}
              </div>
            )}
            {!eventsLoading && !eventsError && deadlineEvents.length > 0 && (
              <ul className="divide-y divide-border-subtle">
                {deadlineEvents.map((evt) => {
                  const payload = evt.payload as Record<string, unknown>;
                  const deadline = payload?.['deadline'] as string;
                  const title = (payload?.['title'] as string) ?? formatEventLabel(evt.type);
                  const description = (payload?.['description'] as string) ?? '';
                  return (
                    <li
                      key={evt.id}
                      className="flex items-start justify-between gap-3 py-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <p className="text-text font-medium truncate">{title}</p>
                        {description && (
                          <p className="text-text-muted mt-0.5 truncate">{description}</p>
                        )}
                      </div>
                      <div className="text-right shrink-0">
                        <p className="text-text font-medium tabular-nums">
                          {formatDeadlineDate(deadline)}
                        </p>
                        <p className="text-text-dim tabular-nums">
                          {new Date(deadline).toLocaleTimeString([], {
                            hour: '2-digit',
                            minute: '2-digit',
                          })}
                        </p>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </section>
      </div>

      {workspaceId && <MorningBriefingCard workspaceId={workspaceId} />}
      {workspaceId && <AnticipationFeed workspaceId={workspaceId} />}
    </div>
  );
}
