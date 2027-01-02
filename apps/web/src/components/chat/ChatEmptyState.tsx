'use client';

import React from 'react';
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

const STARTERS = [
  {
    label: 'Review my resume',
    prompt: 'Review my master resume and suggest concrete improvements.',
  },
  {
    label: 'Search my notes',
    prompt: 'What key notes and saved memories do I have in this workspace?',
  },
  {
    label: 'Plan my job search',
    prompt: 'Help me plan my next job search steps. Ask clarifying questions first.',
  },
];

export function ChatEmptyState({
  commandsState,
  commandsError,
  onSend,
}: ChatEmptyStateProps): React.JSX.Element {
  return (
    <div className="flex min-h-full flex-col items-center justify-center px-4 py-12 text-center max-w-xl mx-auto">
      <h2 className="text-xl font-semibold text-text tracking-tight text-balance">
        What are you working on?
      </h2>
      <div className="mt-5 flex flex-wrap justify-center gap-2">
        {STARTERS.map((s) => (
          <button
            key={s.label}
            type="button"
            onClick={() => onSend(s.prompt)}
            className="rounded-lg border border-border bg-surface px-3.5 py-2 text-xs font-medium text-text transition-colors hover:bg-surface-hover hover:border-border-strong active:bg-surface-200 motion-reduce:transition-none"
          >
            {s.label}
          </button>
        ))}
      </div>
      {commandsState === 'error' && (
        <p className="mt-4 text-xs text-text-dim">
          {commandsError || 'Agent commands are unavailable right now'}
        </p>
      )}
    </div>
  );
}
