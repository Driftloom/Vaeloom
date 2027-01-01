'use client';

import React from 'react';
import Link from 'next/link';
import useSWR from 'swr';
import { CheckIcon } from '@vaeloom/ui-kit';
import { request } from '@/lib/api';
import type { Workspace } from '@vaeloom/shared-types';

/**
 * Compact onboarding strip driven by real backend state:
 *  - workspace: user has at least one workspace
 *  - connector: workspace connectors feed has >= 1 entry
 *  - upload:    workspace document-actions feed has >= 1 entry
 *  - agent:     workspace agent-actions feed has >= 1 entry
 */
export function OnboardingChecklist({ workspaceId }: { workspaceId?: string }) {
  const { data: workspaces, error: wsError } = useSWR<Workspace[]>('/workspaces', (url: string) =>
    request<Workspace[]>(url),
  );
  const { data: docs, error: docsError } = useSWR(
    workspaceId ? `/workspaces/${workspaceId}/document-actions` : null,
    () => request<unknown>(`/workspaces/${workspaceId}/document-actions`),
  );
  const { data: connectors, error: connectorsError } = useSWR(
    workspaceId ? `/workspaces/${workspaceId}/connectors` : null,
    () => request<unknown>(`/workspaces/${workspaceId}/connectors`),
  );
  const { data: agentActions, error: agentActionsError } = useSWR(
    workspaceId ? `/workspaces/${workspaceId}/agent-actions` : null,
    () => request<unknown>(`/workspaces/${workspaceId}/agent-actions`),
  );

  const count = (v: unknown): number => (Array.isArray(v) ? v.length : 0);
  const hasAnyError = Boolean(wsError || docsError || connectorsError || agentActionsError);

  const steps = [
    {
      id: 'ws',
      label: 'Create workspace',
      done: (workspaces?.length ?? 0) > 0,
      href: workspaceId ? `/workspace/${workspaceId}` : '/workspace',
      cta: 'Open workspace',
    },
    {
      id: 'connect',
      label: 'Connect Gmail or Drive',
      done: count(connectors) > 0,
      href: workspaceId
        ? `/workspace/${workspaceId}/capabilities?category=connectors`
        : '/workspace',
      cta: 'Connect source',
    },
    {
      id: 'upload',
      label: 'Upload a document',
      done: count(docs) > 0,
      href: workspaceId ? `/workspace/${workspaceId}/documents` : '/workspace',
      cta: 'Upload document',
    },
    {
      id: 'agent',
      label: 'Run your first agent',
      done: count(agentActions) > 0,
      href: workspaceId ? `/workspace/${workspaceId}/chat` : '/workspace',
      cta: 'Open chat',
    },
  ];

  const doneCount = steps.filter((s) => s.done).length;
  if (doneCount === steps.length) return null;

  const nextStep = steps.find((s) => !s.done);
  const progress = doneCount / steps.length;

  return (
    <section
      aria-label="Workspace setup progress"
      className="rounded-xl border border-border bg-surface px-4 py-3.5 shadow-card"
    >
      <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h2 className="text-sm font-semibold text-text">Get started</h2>
            <span className="text-xs text-text-muted tabular-nums">
              {doneCount} of {steps.length} done
            </span>
            {nextStep && (
              <span className="text-xs text-text-secondary">Next: {nextStep.label}</span>
            )}
          </div>

          <div
            role="progressbar"
            aria-valuenow={doneCount}
            aria-valuemin={0}
            aria-valuemax={steps.length}
            aria-label="Setup steps completed"
            className="h-1 w-full max-w-md overflow-hidden rounded-full bg-surface-200"
          >
            <div
              className="h-full origin-left rounded-full bg-domain-ops transition-transform duration-300"
              style={{ transform: `scaleX(${progress})` }}
            />
          </div>

          <ul className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs">
            {steps.map((step) => (
              <li key={step.id}>
                {step.done ? (
                  <span className="inline-flex items-center gap-1.5 text-text-muted">
                    <CheckIcon size={12} className="text-success shrink-0" />
                    <span className="line-through">{step.label}</span>
                  </span>
                ) : (
                  <Link
                    href={step.href}
                    className={`inline-flex items-center gap-1.5 transition-colors hover:text-text focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent rounded ${
                      step.id === nextStep?.id ? 'font-medium text-text' : 'text-text-dim'
                    }`}
                  >
                    <span
                      aria-hidden="true"
                      className={`h-1.5 w-1.5 rounded-full ${
                        step.id === nextStep?.id ? 'bg-domain-ops' : 'bg-surface-400'
                      }`}
                    />
                    <span>{step.label}</span>
                  </Link>
                )}
              </li>
            ))}
          </ul>

          {hasAnyError && (
            <p className="text-xs text-text-dim">
              Some setup status checks could not load. Counts may be incomplete.
            </p>
          )}
        </div>

        {nextStep && (
          <Link
            href={nextStep.href}
            className="btn-primary btn-sm shrink-0 self-start md:self-center"
          >
            {nextStep.cta}
          </Link>
        )}
      </div>
    </section>
  );
}
