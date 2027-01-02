'use client';

import React, { useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import {
  AlertCircleIcon,
  CheckIcon,
  ChevronDownIcon,
  CpuIcon,
  KeyIcon,
  RefreshCwIcon,
  SearchIcon,
  SparklesIcon,
  ZapIcon,
} from '@vaeloom/ui-kit';
import type { ModelOption, ModelTier, ProviderConnectionInfo } from './types';

export interface ChatModelSelectorProps {
  selectedModel: string;
  selectedProvider?: string;
  onSelectModel: (modelId: string, provider?: string) => void;
  availableModels?: ModelOption[];
  models?: ModelOption[];
  providers?: ProviderConnectionInfo[];
  isLoading?: boolean;
  modelsError?: string | null;
  fetchedAt?: string | null;
  onRefresh?: () => void;
  defaultOpen?: boolean;
  placement?: 'up' | 'down';
  workspaceId?: string;
}

const PROVIDER_DISPLAY: Record<string, string> = {
  openrouter: 'OpenRouter',
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  google: 'Google Gemini',
  groq: 'Groq',
  mistral: 'Mistral AI',
  ollama: 'Ollama',
  custom: 'Custom',
  typesafe: 'TypeSafe AI',
};

type CapabilityFilter = 'all' | 'reasoning' | 'tools' | 'free';

function TierIcon({ tier, className = '' }: { tier: ModelTier; className?: string }) {
  if (tier === 'fast') return <ZapIcon size={13} className={className} aria-hidden="true" />;
  if (tier === 'balanced') {
    return <SparklesIcon size={13} className={className} aria-hidden="true" />;
  }
  return <CpuIcon size={13} className={className} aria-hidden="true" />;
}

function compactModelName(name: string): string {
  return name.replace(
    /^(Ollama Cloud|OpenAI:|OpenAI|Anthropic:|Anthropic|Groq|Google:|Google|TypeSafe AI)\s+/i,
    '',
  );
}

function formatContext(maxTokens?: number | null): string | null {
  if (typeof maxTokens !== 'number' || maxTokens <= 0) return null;
  if (maxTokens >= 1_000_000) {
    const m = maxTokens / 1_000_000;
    return `${Number.isInteger(m) ? m : m.toFixed(1)}M ctx`;
  }
  return `${Math.round(maxTokens / 1000)}k ctx`;
}

function formatInputPer1m(model: ModelOption): string | null {
  if (model.isFree === true) return 'Free';
  if (model.pricingKnown === false) return null;
  if (model.inputCostPer1m !== undefined) {
    return `$${model.inputCostPer1m.toFixed(2)}/1M in`;
  }
  if (model.pricingKnown === true && typeof model.costPer1kInput === 'number') {
    return `$${(model.costPer1kInput * 1000).toFixed(2)}/1M in`;
  }
  return null;
}

export function ChatModelSelector({
  selectedModel,
  selectedProvider,
  onSelectModel,
  availableModels = [],
  models,
  providers = [],
  isLoading = false,
  modelsError = null,
  fetchedAt = null,
  onRefresh,
  defaultOpen = false,
  placement = 'up',
  workspaceId,
}: ChatModelSelectorProps): React.JSX.Element {
  const [isOpen, setIsOpen] = useState(defaultOpen);
  const [filterCap, setFilterCap] = useState<CapabilityFilter>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (defaultOpen) setIsOpen(true);
  }, [defaultOpen]);

  const safeModels = useMemo(() => models ?? availableModels ?? [], [models, availableModels]);
  const hasModels = safeModels.length > 0;
  const activeModel =
    safeModels.find(
      (m) => m.id === selectedModel && (!selectedProvider || m.provider === selectedProvider),
    ) ??
    safeModels.find((m) => m.id === selectedModel) ??
    safeModels[0];
  const byokHref = workspaceId ? `/workspace/${workspaceId}/settings?tab=byok` : '/settings';

  useEffect(() => {
    if (!isOpen) return;
    if (safeModels.length > 5) {
      const id = window.requestAnimationFrame(() => searchRef.current?.focus());
      return () => window.cancelAnimationFrame(id);
    }
    return undefined;
  }, [isOpen, safeModels.length]);

  useEffect(() => {
    if (!isOpen) return;
    function handleClickOutside(e: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setIsOpen(false);
      }
    }
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        setIsOpen(false);
        triggerRef.current?.focus();
      }
    }
    document.addEventListener('mousedown', handleClickOutside);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen]);

  const hasFreeOption = useMemo(() => safeModels.some((m) => m.isFree === true), [safeModels]);

  const filteredModels = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return safeModels.filter((m) => {
      if (filterCap === 'reasoning' && !m.supportsReasoningEffort) return false;
      if (filterCap === 'tools' && m.supportsTools !== true) return false;
      if (filterCap === 'free' && m.isFree !== true) return false;
      if (!q) return true;
      const provLabel = (PROVIDER_DISPLAY[m.provider] ?? m.provider).toLowerCase();
      return (
        m.id.toLowerCase().includes(q) || m.name.toLowerCase().includes(q) || provLabel.includes(q)
      );
    });
  }, [safeModels, filterCap, searchQuery]);

  const groupedModels = useMemo(() => {
    const groups = new Map<string, ModelOption[]>();
    for (const m of filteredModels) {
      const list = groups.get(m.provider) ?? [];
      list.push(m);
      groups.set(m.provider, list);
    }
    return Array.from(groups.entries());
  }, [filteredModels]);

  const erroredProviders = useMemo(
    () => providers.filter((p) => p.status === 'error'),
    [providers],
  );
  const missingProviders = useMemo(
    () => providers.filter((p) => p.status === 'missing_key'),
    [providers],
  );

  const panelPosition =
    placement === 'up'
      ? 'sm:bottom-full sm:mb-2 sm:top-auto'
      : 'sm:top-full sm:mt-2 sm:bottom-auto';

  const triggerLabel =
    isLoading && !hasModels
      ? 'Loading…'
      : activeModel
        ? compactModelName(activeModel.name)
        : 'Add key';

  const ariaLabel = activeModel
    ? `Select model: ${activeModel.name}`
    : isLoading
      ? 'Loading models'
      : 'No model connected — add API key';

  const syncedTime = fetchedAt
    ? new Date(fetchedAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    : null;

  const renderModelOption = (model: ModelOption) => {
    const isSelected =
      model.id === selectedModel && (!selectedProvider || model.provider === selectedProvider);
    const contextLabel = formatContext(model.maxTokens);
    const priceLabel = formatInputPer1m(model);

    return (
      <button
        key={`${model.provider}:${model.id}`}
        type="button"
        role="option"
        aria-selected={isSelected}
        onClick={() => {
          onSelectModel(model.id, model.provider);
          setIsOpen(false);
          triggerRef.current?.focus();
        }}
        className={`flex w-full items-start justify-between gap-2 rounded-lg border p-2.5 text-left transition-colors ${
          isSelected
            ? 'border-border-strong bg-surface-hover'
            : 'border-border-subtle bg-surface hover:border-border-strong hover:bg-surface-hover'
        }`}
        data-testid={`model-option-${model.id}`}
      >
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs font-medium text-text break-words">{model.name}</span>
            {model.isCustom && (
              <span className="rounded border border-border bg-surface-200 px-1.5 py-0.5 text-xs text-text-secondary">
                Custom
              </span>
            )}
            {model.supportsReasoningEffort && (
              <span className="rounded border border-info/25 bg-info/10 px-1.5 py-0.5 text-xs text-info-fg">
                Reasoning
              </span>
            )}
            {model.supportsTools === true && (
              <span className="rounded border border-border bg-surface-200 px-1.5 py-0.5 text-xs text-text-secondary">
                Tools
              </span>
            )}
          </div>
          {model.description && (
            <p className="mt-0.5 line-clamp-1 text-xs text-text-dim">{model.description}</p>
          )}
          {(contextLabel || priceLabel) && (
            <div className="mt-1 flex items-center gap-2.5 text-xs text-text-muted tabular-nums">
              {contextLabel && <span>{contextLabel}</span>}
              {priceLabel && (
                <span className={model.isFree ? 'text-success-fg' : undefined}>{priceLabel}</span>
              )}
            </div>
          )}
        </div>
        {isSelected && (
          <CheckIcon size={14} className="mt-0.5 shrink-0 text-success-fg" aria-hidden="true" />
        )}
      </button>
    );
  };

  return (
    <div className="relative inline-flex items-center" ref={containerRef}>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setIsOpen((prev) => !prev)}
        className={`inline-flex h-10 min-w-10 shrink-0 items-center justify-center gap-1 rounded-lg border px-2 text-xs font-medium transition-colors motion-reduce:transition-none focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent/40 sm:h-8 sm:min-w-8 ${
          !hasModels && !isLoading
            ? 'border-border-strong bg-surface-100 text-text hover:bg-surface-hover'
            : isOpen
              ? 'border-border-strong bg-surface-200 text-text'
              : 'border-transparent bg-transparent text-text-secondary hover:border-border hover:bg-surface-hover hover:text-text'
        }`}
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        aria-label={ariaLabel}
        title={activeModel ? `Model: ${activeModel.name}` : ariaLabel}
        data-testid="chat-model-selector-trigger"
      >
        {!hasModels && !isLoading ? (
          <KeyIcon size={13} className="shrink-0 text-text-secondary" aria-hidden="true" />
        ) : activeModel ? (
          <TierIcon tier={activeModel.tier} className="shrink-0 text-text-muted" />
        ) : (
          <RefreshCwIcon
            size={13}
            className={`shrink-0 text-text-muted ${isLoading ? 'animate-spin motion-reduce:animate-none' : ''}`}
            aria-hidden="true"
          />
        )}
        <span className="hidden max-w-[136px] truncate font-medium text-text sm:inline">
          {triggerLabel}
        </span>
        <ChevronDownIcon
          size={12}
          className={`hidden text-text-dim transition-transform duration-150 sm:inline ${isOpen ? 'rotate-180' : ''}`}
          aria-hidden="true"
        />
      </button>

      {isOpen && (
        <div
          role="dialog"
          aria-label="Model selection"
          data-testid="chat-model-selector-popover"
          className={`fixed bottom-[120px] left-3 right-3 z-50 flex max-h-[min(68vh,520px)] flex-col overflow-hidden rounded-xl border border-border bg-surface-elevated p-3 shadow-elevated sm:absolute sm:left-0 sm:right-auto sm:max-h-[min(70vh,520px)] sm:w-96 ${panelPosition}`}
        >
          <div className="mb-2 flex shrink-0 items-center justify-between gap-2 border-b border-border-subtle pb-2">
            <div className="min-w-0">
              <h2 className="text-xs font-semibold text-text">Models</h2>
              <p className="text-xs text-text-muted">
                {hasModels
                  ? `${safeModels.length} live model${safeModels.length === 1 ? '' : 's'}${syncedTime ? ` · synced ${syncedTime}` : ''}`
                  : isLoading
                    ? 'Fetching live models…'
                    : 'No provider connected'}
              </p>
            </div>
            {onRefresh && (
              <button
                type="button"
                onClick={onRefresh}
                disabled={isLoading}
                aria-label="Refresh models"
                data-testid="chat-models-refresh-btn"
                className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-surface px-2 text-xs text-text-secondary transition-colors hover:bg-surface-hover hover:text-text disabled:opacity-50"
              >
                <RefreshCwIcon
                  size={12}
                  className={isLoading ? 'animate-spin motion-reduce:animate-none' : ''}
                  aria-hidden="true"
                />
                <span>Refresh</span>
              </button>
            )}
          </div>

          {(modelsError || erroredProviders.length > 0) && (
            <div
              className="mb-2.5 shrink-0 space-y-1.5 rounded-lg border border-error/30 bg-error/10 p-2 text-xs text-error-fg"
              role="alert"
            >
              {modelsError && (
                <div className="flex items-start gap-1.5">
                  <AlertCircleIcon size={13} className="mt-0.5 shrink-0" aria-hidden="true" />
                  <span>{modelsError}</span>
                </div>
              )}
              {erroredProviders.map((p) => (
                <div key={p.id} className="flex items-center justify-between gap-2">
                  <span className="truncate">
                    {p.label}: {p.error || 'Failed to fetch'}
                  </span>
                  <Link
                    href={`${byokHref}&provider=${encodeURIComponent(p.id)}`}
                    onClick={() => setIsOpen(false)}
                    className="shrink-0 font-medium underline hover:opacity-80"
                  >
                    Fix key
                  </Link>
                </div>
              ))}
            </div>
          )}

          {hasModels ? (
            <>
              {(safeModels.length > 5 || searchQuery.trim().length > 0) && (
                <div className="relative mb-2 shrink-0">
                  <SearchIcon
                    size={13}
                    className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-text-dim"
                    aria-hidden="true"
                  />
                  <input
                    ref={searchRef}
                    type="search"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search models or providers…"
                    aria-label="Search models"
                    data-testid="chat-models-search"
                    className="w-full rounded-lg border border-border bg-surface py-1.5 pl-8 pr-2.5 text-xs text-text placeholder:text-text-dim focus:border-accent focus:outline-hidden"
                  />
                </div>
              )}

              <div className="mb-2.5 flex shrink-0 gap-1 rounded-lg border border-border-subtle bg-surface-100 p-0.5">
                {(
                  [
                    'all',
                    'reasoning',
                    'tools',
                    ...(hasFreeOption ? ['free'] : []),
                  ] as CapabilityFilter[]
                ).map((cap) => (
                  <button
                    key={cap}
                    type="button"
                    onClick={() => setFilterCap(cap)}
                    className={`flex-1 rounded-md py-1 text-xs font-medium capitalize transition-colors ${
                      filterCap === cap
                        ? 'border border-border bg-surface-elevated text-text'
                        : 'border border-transparent text-text-muted hover:text-text'
                    }`}
                  >
                    {cap}
                  </button>
                ))}
              </div>

              <div className="min-h-0 flex-1 space-y-3 overflow-y-auto pr-0.5" role="listbox">
                {groupedModels.length === 0 ? (
                  <p className="py-6 text-center text-xs text-text-dim">
                    No models match your search or filter.
                  </p>
                ) : (
                  groupedModels.map(([providerId, items]) => (
                    <div key={providerId}>
                      <div className="mb-1.5 flex items-center justify-between px-1 text-xs font-medium text-text-secondary">
                        <span>{PROVIDER_DISPLAY[providerId] ?? providerId}</span>
                        <span className="text-text-dim tabular-nums">{items.length}</span>
                      </div>
                      <div className="space-y-1.5">{items.map(renderModelOption)}</div>
                    </div>
                  ))
                )}
              </div>
            </>
          ) : (
            <div
              className="rounded-lg border border-border-subtle bg-surface-100 p-4 text-center"
              data-testid="chat-model-selector-empty"
            >
              <p className="text-xs font-medium text-text">
                {isLoading ? 'Checking connected providers…' : 'No models connected yet'}
              </p>
              {!isLoading && (
                <>
                  <p className="mt-1 text-xs text-text-muted">
                    Add an API key to fetch live chat models from your provider.
                  </p>
                  <Link
                    href={byokHref}
                    onClick={() => setIsOpen(false)}
                    className="mt-3 inline-flex h-8 items-center gap-1.5 rounded-lg bg-action px-3 text-xs font-medium text-action-fg transition-colors hover:bg-action-hover"
                  >
                    <KeyIcon size={12} aria-hidden="true" />
                    Add API key
                  </Link>
                </>
              )}
            </div>
          )}

          {missingProviders.length > 0 && hasModels && (
            <div className="mt-2.5 shrink-0 border-t border-border-subtle pt-2">
              <div className="mb-1.5 px-1 text-xs text-text-dim">Connect more providers</div>
              <div className="flex flex-wrap gap-1.5">
                {missingProviders.map((p) => (
                  <Link
                    key={p.id}
                    href={`${byokHref}&provider=${encodeURIComponent(p.id)}`}
                    onClick={() => setIsOpen(false)}
                    className="inline-flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-xs text-text-secondary transition-colors hover:border-border-strong hover:bg-surface-hover hover:text-text"
                  >
                    <KeyIcon size={10} aria-hidden="true" />
                    <span>{p.label}</span>
                  </Link>
                ))}
              </div>
            </div>
          )}

          {workspaceId && (
            <div className="mt-2.5 shrink-0 border-t border-border-subtle pt-2">
              <Link
                href={byokHref}
                onClick={() => setIsOpen(false)}
                className="inline-flex w-full items-center justify-between rounded-lg px-2 py-1.5 text-xs text-text-secondary transition-colors hover:bg-surface-hover hover:text-text"
              >
                <span className="inline-flex items-center gap-1.5">
                  <KeyIcon size={12} aria-hidden="true" />
                  Manage API keys &amp; custom models
                </span>
              </Link>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
