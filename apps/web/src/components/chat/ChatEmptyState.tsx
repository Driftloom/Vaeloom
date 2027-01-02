'use client';

import React from 'react';
import Link from 'next/link';
import { AlertCircleIcon, KeyIcon, RefreshCwIcon } from '@vaeloom/ui-kit';
import type { LoadState } from './chat-api';
import type { ProviderConnectionInfo } from './types';

export interface ChatEmptyStateProps {
  commandsState: LoadState;
  commandsError?: string;
  onSend: (text: string) => void;
  workspaceId?: string;
  hasModels?: boolean;
  modelsLoading?: boolean;
  modelsError?: string | null;
  providers?: ProviderConnectionInfo[];
  onRefreshModels?: () => void;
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
  workspaceId,
  hasModels = true,
  modelsLoading = false,
  modelsError = null,
  providers = [],
  onRefreshModels,
}: ChatEmptyStateProps): React.JSX.Element {
  const erroredProviders = providers.filter((p) => p.status === 'error');
  const showSetupCard = !modelsLoading && !hasModels;
  const byokHref = workspaceId ? `/workspace/${workspaceId}/settings?tab=byok` : '/settings';

  if (showSetupCard) {
    return (
      <div
        className="mx-auto flex min-h-full max-w-lg flex-col items-center justify-center px-4 py-12 text-center"
        data-testid="chat-no-models-empty-state"
      >
        <div className="mb-4 flex h-11 w-11 items-center justify-center rounded-xl border border-border bg-surface-100 text-text">
          <KeyIcon size={20} aria-hidden="true" />
        </div>
        <h2 className="text-xl font-semibold tracking-tight text-text text-balance">
          Connect an AI provider to start chatting
        </h2>
        <p className="mt-2 max-w-md text-sm text-text-muted">
          Add an API key for OpenRouter, OpenAI, Anthropic, Google, Groq, Mistral, Ollama, or a
          custom endpoint. Available chat models load automatically.
        </p>

        <div className="mt-5 flex flex-wrap items-center justify-center gap-2.5">
          <Link
            href={byokHref}
            className="inline-flex h-10 items-center gap-2 rounded-lg bg-action px-4 text-xs font-medium text-action-fg transition-colors hover:bg-action-hover sm:h-9"
          >
            <KeyIcon size={14} aria-hidden="true" />
            Add API key
          </Link>
          {onRefreshModels && (
            <button
              type="button"
              onClick={onRefreshModels}
              className="inline-flex h-10 items-center gap-1.5 rounded-lg border border-border-strong bg-surface px-3.5 text-xs font-medium text-text transition-colors hover:bg-surface-hover sm:h-9"
            >
              <RefreshCwIcon size={13} aria-hidden="true" />
              Refresh models
            </button>
          )}
        </div>

        {(erroredProviders.length > 0 || modelsError) && (
          <div className="mt-5 w-full space-y-1.5 rounded-xl border border-error/30 bg-error/10 p-3 text-left">
            {modelsError && (
              <p className="flex items-start gap-2 text-xs text-error-fg">
                <AlertCircleIcon size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
                <span>{modelsError}</span>
              </p>
            )}
            {erroredProviders.map((p) => (
              <div
                key={p.id}
                className="flex items-center justify-between gap-2 text-xs text-error-fg"
              >
                <span className="truncate">
                  {p.label}: {p.error || 'Could not load models'}
                </span>
                <Link
                  href={`${byokHref}&provider=${encodeURIComponent(p.id)}`}
                  className="shrink-0 font-medium underline hover:opacity-80"
                >
                  Fix key
                </Link>
              </div>
            ))}
          </div>
        )}

        <p className="mt-4 text-xs text-text-dim">
          Keys are Fernet-encrypted at rest and never exposed to the browser.
        </p>
      </div>
    );
  }

  return (
    <div className="mx-auto flex min-h-full max-w-xl flex-col items-center justify-center px-4 py-12 text-center">
      <h2 className="text-xl font-semibold tracking-tight text-text text-balance">
        What are you working on?
      </h2>
      <div className="mt-5 flex flex-wrap justify-center gap-2">
        {STARTERS.map((s) => (
          <button
            key={s.label}
            type="button"
            onClick={() => onSend(s.prompt)}
            className="rounded-lg border border-border bg-surface px-3.5 py-2 text-xs font-medium text-text transition-colors hover:border-border-strong hover:bg-surface-hover active:bg-surface-200 motion-reduce:transition-none"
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
