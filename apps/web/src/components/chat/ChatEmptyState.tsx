'use client';

import React from 'react';
import { SparklesIcon } from '@vaeloom/ui-kit';
import type { LoadState } from './chat-api';
import type { SlashCommand } from './types';

export interface ChatEmptyStateProps {
  commands: SlashCommand[];
  commandsState: LoadState;
  commandsError?: string;
  onPickCommand: (trigger: string, agent: string) => void;
  onSend: (text: string) => void;
  activeAgent?: string;
}

const MAX_VISIBLE_COMMANDS = 8;
const UNAVAILABLE_MESSAGE = 'Agent commands are unavailable right now';

interface PromptStarter {
  label: string;
  prompt: string;
  category: 'all' | 'career' | 'vault' | 'docs';
  agentTag?: string;
}

const ALL_STARTERS: PromptStarter[] = [
  {
    label: 'Run ATS Resume Audit',
    prompt: 'Audit my resume for ATS parseability, heading structure, and keyword density.',
    category: 'career',
    agentTag: 'resume',
  },
  {
    label: 'Optimize Experience Bullets',
    prompt: 'Transform my experience bullets into quantified impact statements with metrics.',
    category: 'career',
    agentTag: 'resume',
  },
  {
    label: 'Query Memory & Notes',
    prompt: 'What key insights, projects, and notes are in my Memory and synced notes?',
    category: 'vault',
  },
  {
    label: 'Summarize Uploaded Document',
    prompt: 'Summarize the uploaded document into key entities, decisions, and action items.',
    category: 'docs',
  },
  {
    label: 'Plan Targeted Job Search',
    prompt:
      'Help me plan a strategic job search campaign step by step. Ask clarifying questions first.',
    category: 'career',
  },
  {
    label: 'What can you do?',
    prompt: 'What can you do here? Which agents are available to me?',
    category: 'all',
  },
];

export function ChatEmptyState({
  commands,
  commandsState,
  commandsError,
  onPickCommand,
  onSend,
  activeAgent,
}: ChatEmptyStateProps): React.JSX.Element {
  const [activeCategory, setActiveCategory] = React.useState<'all' | 'career' | 'vault' | 'docs'>(
    'all',
  );
  const visibleCommands = commands.slice(0, MAX_VISIBLE_COMMANDS);

  const isResumeAgent = activeAgent === 'resume' || activeAgent === 'resume_agent';

  const filteredStarters = ALL_STARTERS.filter((s) => {
    if (isResumeAgent) {
      return s.category === 'career' || s.agentTag === 'resume' || s.category === 'all';
    }
    if (activeCategory === 'all') return true;
    return s.category === activeCategory;
  });

  return (
    <div className="py-6 md:py-10 text-center max-w-2xl mx-auto px-4">
      <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-xl bg-action text-sm font-semibold text-action-fg shadow-card">
        V
      </div>
      <h2 className="mt-4 text-2xl font-semibold text-text tracking-tight">How can we help?</h2>
      <p className="mt-1 text-sm text-text-muted">
        Ask anything, or mention <span className="font-mono text-text">@agent</span> and run{' '}
        <span className="font-mono text-text">/command</span>
      </p>

      {/* Deep-link banner when resume agent is selected */}
      {isResumeAgent && (
        <div className="mt-4 inline-flex items-center gap-2 px-3 py-1.5 rounded-full border border-border bg-surface-100 text-xs text-text font-medium">
          <SparklesIcon size={13} className="text-domain-career shrink-0" aria-hidden="true" />
          <span>Resume &amp; career focused — grounded in your saved templates</span>
        </div>
      )}

      {/* Category Filter Pills (if not auto-pinned to resume agent) */}
      {!isResumeAgent && (
        <div className="mt-5 flex flex-wrap items-center justify-center gap-1.5">
          {[
            { id: 'all', label: 'All prompts' },
            { id: 'career', label: 'Career & ATS' },
            { id: 'vault', label: 'Memory & Notes' },
            { id: 'docs', label: 'Documents' },
          ].map((cat) => (
            <button
              key={cat.id}
              type="button"
              onClick={() => setActiveCategory(cat.id as 'all' | 'career' | 'vault' | 'docs')}
              className={`px-3 py-1 rounded-full text-xs font-medium transition-colors ${
                activeCategory === cat.id
                  ? 'bg-action text-action-fg'
                  : 'bg-surface-100 text-text-secondary hover:text-text hover:bg-surface-200 border border-border'
              }`}
            >
              {cat.label}
            </button>
          ))}
        </div>
      )}

      {/* Dynamic Starters Grid */}
      <div className="mt-5">
        <p className="text-xs font-medium text-text-muted mb-2.5">Recommended starters</p>
        <div className="flex flex-wrap justify-center gap-2">
          {filteredStarters.map((p) => (
            <button
              key={p.label}
              type="button"
              onClick={() => onSend(p.prompt)}
              className="rounded-lg border border-border bg-surface px-3.5 py-2 text-xs font-medium text-text transition-colors hover:bg-surface-hover hover:border-border-strong active:bg-surface-200 motion-reduce:transition-none"
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>

      {/* Slash Commands Grid */}
      <div className="mt-6 pt-5 border-t border-border-subtle">
        <p className="text-xs font-medium text-text-muted mb-2.5">Agent commands</p>
        {commandsState === 'loading' ? (
          <p role="status" className="text-xs text-text-dim">
            Loading commands…
          </p>
        ) : commandsState === 'error' ? (
          <p className="text-xs text-text-dim">
            {commandsError !== undefined && commandsError.trim().length > 0
              ? commandsError
              : UNAVAILABLE_MESSAGE}
          </p>
        ) : visibleCommands.length === 0 ? (
          <p className="text-xs text-text-dim">No commands published for this workspace.</p>
        ) : (
          <div
            role="group"
            aria-label="Agent commands"
            className="flex flex-wrap items-center justify-center gap-1.5"
          >
            {visibleCommands.map((c) => {
              const desc = c.description || c.desc || '';
              return (
                <button
                  key={c.trigger}
                  type="button"
                  onClick={() => onPickCommand(c.trigger, c.agent)}
                  title={desc.length > 0 ? desc : undefined}
                  className="inline-flex max-w-[230px] items-center gap-1.5 rounded-lg border border-border bg-surface px-2.5 py-1.5 text-xs text-text transition-colors hover:bg-surface-hover hover:border-border-strong active:bg-surface-200 motion-reduce:transition-none"
                >
                  <span
                    aria-hidden="true"
                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${c.color ?? 'bg-domain-chat'}`}
                  />
                  <span className="font-mono text-text shrink-0">{c.trigger}</span>
                  {desc && (
                    <span className="hidden sm:inline truncate text-text-muted">{desc}</span>
                  )}
                </button>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
