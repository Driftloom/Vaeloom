'use client';

import React, { useState } from 'react';
import { AlertTriangleIcon, CheckIcon, MessageIcon, ZapIcon } from '@vaeloom/ui-kit';
import type { ParallelAgentOutput } from './types';
import { ChatMarkdown } from './ChatMarkdown';
import { SPECIALIST_AGENTS } from './ChatAgentSquadSelector';

export interface ParallelAgentStreamCardProps {
  parallelOutputs: Record<string, ParallelAgentOutput>;
  synthesisText?: string;
  isStreaming?: boolean;
  onSelectAgent?: (agentName: string) => void;
}

const AGENT_COLORS: Record<string, string> = {
  resume: 'rgb(var(--domain-career))',
  ats: 'rgb(var(--domain-memory))',
  job_search: 'rgb(var(--domain-agents))',
  career: 'rgb(var(--domain-docs))',
  application: 'rgb(var(--domain-ops))',
  slack: 'rgb(var(--domain-chat))',
  planning: 'rgb(var(--domain-tools))',
};

function getAgentMeta(agentName: string) {
  const normalized = agentName.toLowerCase().replace(/[^a-z0-9_]/g, '');
  const matched = SPECIALIST_AGENTS.find((a) => a.id === normalized || normalized.includes(a.id));
  return {
    displayName: matched?.name ?? agentName.replace(/_/g, ' '),
    role: matched?.role ?? 'Specialist Agent',
    color: matched?.color ?? AGENT_COLORS[normalized] ?? 'rgb(var(--text-dim))',
  };
}

export function ParallelAgentStreamCard({
  parallelOutputs,
  synthesisText,
  isStreaming = false,
  onSelectAgent,
}: ParallelAgentStreamCardProps): React.JSX.Element | null {
  const agentEntries = Object.entries(parallelOutputs || {});
  const [mobileActiveAgent, setMobileActiveAgent] = useState<string>(agentEntries[0]?.[0] ?? '');

  if (agentEntries.length === 0) return null;

  return (
    <div
      className="my-3 rounded-xl border border-border bg-surface p-3.5 space-y-3"
      data-testid="parallel-agent-stream-container"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border-subtle pb-2">
        <div className="flex items-center gap-2">
          <span className="h-2 w-2 rounded-full bg-text-secondary" aria-hidden="true" />
          <h2 className="text-xs font-semibold text-text">Parallel agent outputs</h2>
          <span className="rounded-full bg-surface-200 border border-border px-2 py-0.5 text-[10px] font-mono text-text-secondary tabular-nums">
            {agentEntries.length} {agentEntries.length === 1 ? 'specialist' : 'specialists'}
          </span>
        </div>
        {isStreaming && (
          <span className="text-[11px] font-mono text-text-muted">Updating live…</span>
        )}
      </div>

      {/* Mobile Tab Switcher */}
      {agentEntries.length > 1 && (
        <div className="flex gap-1 md:hidden overflow-x-auto pb-1">
          {agentEntries.map(([agentName, output]) => {
            const meta = getAgentMeta(agentName);
            const isActive = (mobileActiveAgent || agentEntries[0]?.[0]) === agentName;
            return (
              <button
                key={agentName}
                type="button"
                onClick={() => setMobileActiveAgent(agentName)}
                className={`flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium border transition-colors shrink-0 ${
                  isActive
                    ? 'border-border-strong bg-surface-200 text-text'
                    : 'border-border bg-surface-100 text-text-muted'
                }`}
              >
                <span
                  className="w-1.5 h-1.5 rounded-full"
                  style={{ backgroundColor: meta.color }}
                />
                <span className="capitalize">{meta.displayName}</span>
                {output.status === 'streaming' && (
                  <span className="w-1.5 h-1.5 rounded-full bg-warning" />
                )}
              </button>
            );
          })}
        </div>
      )}

      {/* Specialist Stream Grid (flat hairline dividers, avoiding nested card boxes) */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-x-4 gap-y-3 divide-y divide-border-subtle md:divide-y-0">
        {agentEntries.map(([agentName, output]) => {
          const meta = getAgentMeta(agentName);
          const isMobileVisible = (mobileActiveAgent || agentEntries[0]?.[0]) === agentName;

          return (
            <div
              key={agentName}
              className={`flex flex-col pt-3 first:pt-0 md:pt-0 md:border-l md:first:border-l-0 md:border-border-subtle md:pl-4 md:first:pl-0 ${
                isMobileVisible ? 'flex' : 'hidden md:flex'
              }`}
              data-testid={`parallel-stream-card-${agentName}`}
            >
              {/* Header */}
              <div className="flex items-start justify-between gap-2 pb-2 mb-2 border-b border-border-subtle">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span
                      className="w-2 h-2 rounded-full shrink-0"
                      style={{ backgroundColor: meta.color }}
                      aria-hidden="true"
                    />
                    <h3 className="text-xs font-semibold text-text capitalize truncate">
                      {meta.displayName}
                    </h3>
                  </div>
                  <p className="text-[10px] font-mono text-text-dim mt-0.5">{meta.role}</p>
                </div>

                {/* Status Badge */}
                <div className="shrink-0">
                  {output.status === 'streaming' && (
                    <span className="inline-flex items-center gap-1 rounded bg-warning/15 px-1.5 py-0.5 text-[10px] font-mono text-warning-fg border border-warning/30">
                      <svg
                        className="animate-spin motion-reduce:animate-none h-2.5 w-2.5"
                        xmlns="http://www.w3.org/2000/svg"
                        fill="none"
                        viewBox="0 0 24 24"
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
                      {output.phase ?? 'Streaming'}
                    </span>
                  )}
                  {output.status === 'completed' && (
                    <span className="inline-flex items-center gap-1 rounded bg-success/15 px-1.5 py-0.5 text-[10px] font-mono text-success-fg border border-success/30">
                      <CheckIcon size={10} aria-hidden="true" />
                      Done
                    </span>
                  )}
                  {output.status === 'error' && (
                    <span className="inline-flex items-center gap-1 rounded bg-error/15 px-1.5 py-0.5 text-[10px] font-mono text-error-fg border border-error/30">
                      <AlertTriangleIcon size={10} aria-hidden="true" />
                      Error
                    </span>
                  )}
                </div>
              </div>

              {/* Token Content */}
              <div className="flex-1 overflow-y-auto max-h-48 min-h-[72px] text-xs text-text-muted leading-relaxed pr-1">
                {output.tokens ? (
                  <ChatMarkdown>{output.tokens}</ChatMarkdown>
                ) : output.summary ? (
                  <p className="text-text">{output.summary}</p>
                ) : output.status === 'error' ? (
                  <p className="text-error-fg">{output.error || 'Could not complete this step.'}</p>
                ) : (
                  <p className="text-text-dim italic text-[11px]">Analyzing request…</p>
                )}
              </div>

              {/* Action Footer */}
              {onSelectAgent && (
                <div className="pt-2 mt-2 flex justify-end">
                  <button
                    type="button"
                    onClick={() => onSelectAgent(agentName)}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-medium text-text bg-surface-100 hover:bg-surface-hover border border-border transition-colors cursor-pointer"
                    title={`Focus next message on @${agentName}`}
                    aria-label={`Continue with @${agentName}`}
                  >
                    <MessageIcon size={10} aria-hidden="true" />
                    Continue with @{agentName}
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Combined Summary */}
      {synthesisText && (
        <div
          className="pt-3 mt-1 border-t border-border-subtle space-y-1.5"
          data-testid="parallel-synthesis-card"
        >
          <div className="flex items-center gap-1.5">
            <ZapIcon size={12} className="text-text-muted" aria-hidden="true" />
            <h3 className="text-xs font-semibold text-text">Combined summary</h3>
          </div>
          <div className="text-xs text-text leading-relaxed">
            <ChatMarkdown>{synthesisText}</ChatMarkdown>
          </div>
        </div>
      )}
    </div>
  );
}
