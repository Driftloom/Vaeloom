'use client';

import React, { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import {
  CheckIcon,
  ChevronDownIcon,
  CpuIcon,
  KeyIcon,
  SparklesIcon,
  ZapIcon,
} from '@vaeloom/ui-kit';
import type { ModelOption, ModelTier } from './types';

export interface ChatModelSelectorProps {
  selectedModel: string;
  onSelectModel: (modelId: string) => void;
  availableModels?: ModelOption[];
  models?: ModelOption[];
  isLoading?: boolean;
  defaultOpen?: boolean;
  placement?: 'up' | 'down';
  workspaceId?: string;
}

const TIER_LABELS: Record<ModelTier, string> = {
  fast: 'Fast',
  balanced: 'Balanced',
  powerful: 'Powerful',
};

function TierIcon({ tier, className = '' }: { tier: ModelTier; className?: string }) {
  if (tier === 'fast') return <ZapIcon size={13} className={className} aria-hidden="true" />;
  if (tier === 'balanced') {
    return <SparklesIcon size={13} className={className} aria-hidden="true" />;
  }
  return <CpuIcon size={13} className={className} aria-hidden="true" />;
}

function compactModelName(name: string): string {
  return name.replace(/^(Ollama Cloud|OpenAI|Anthropic|Groq|Google|TypeSafe AI)\s+/i, '');
}

function formatInputPer1m(model: ModelOption): string | null {
  const per1m =
    model.inputCostPer1m ??
    (model.costPer1kInput !== undefined ? model.costPer1kInput * 1000 : undefined);
  if (per1m === undefined) return null;
  return `$${per1m.toFixed(2)}/1M in`;
}

export function ChatModelSelector({
  selectedModel,
  onSelectModel,
  availableModels = [],
  models,
  isLoading = false,
  defaultOpen = false,
  placement = 'up',
  workspaceId,
}: ChatModelSelectorProps): React.JSX.Element {
  const [isOpen, setIsOpen] = useState(defaultOpen);
  const [filterTier, setFilterTier] = useState<ModelTier | 'all'>('all');
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (defaultOpen) setIsOpen(true);
  }, [defaultOpen]);

  const safeModels = models ?? availableModels ?? [];
  const activeModel = safeModels.find((m) => m.id === selectedModel) ??
    safeModels[0] ?? {
      id: selectedModel,
      name: selectedModel,
      provider: 'ollama' as const,
      tier: 'balanced' as const,
      maxTokens: 32768,
    };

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

  const filteredModels =
    filterTier === 'all' ? safeModels : safeModels.filter((m) => m.tier === filterTier);
  const readyModels = filteredModels.filter((m) => m.status !== 'byok_required');
  const byokModels = filteredModels.filter((m) => m.status === 'byok_required');
  const panelPosition =
    placement === 'up'
      ? 'sm:bottom-full sm:mb-2 sm:top-auto'
      : 'sm:top-full sm:mt-2 sm:bottom-auto';

  const renderModelOption = (model: ModelOption, isByok: boolean) => {
    const isSelected = model.id === selectedModel;
    const priceLabel = formatInputPer1m(model);

    return (
      <button
        key={model.id}
        type="button"
        role="option"
        aria-selected={isSelected}
        onClick={() => {
          onSelectModel(model.id);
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
            <span className="text-xs font-medium text-text">{model.name}</span>
            <span className="inline-block rounded border border-border bg-surface-200 px-1.5 py-0.5 text-xs text-text-secondary">
              {model.provider === 'custom' ? 'Custom' : model.provider}
            </span>
            {model.isCustom && model.provider !== 'custom' && (
              <span className="rounded border border-border bg-surface-200 px-1.5 py-0.5 text-xs text-text-secondary">
                Custom
              </span>
            )}
            {model.supportsReasoningEffort && (
              <span className="rounded border border-info/25 bg-info/10 px-1.5 py-0.5 text-xs text-info-fg">
                Reasoning
              </span>
            )}
            {isByok ? (
              <span className="inline-flex items-center gap-1 rounded border border-warning/30 bg-warning/10 px-1.5 py-0.5 text-xs text-warning-fg">
                <KeyIcon size={11} aria-hidden="true" />
                BYOK
              </span>
            ) : model.cognitiveRole === 'system1' || model.systemRole === 'system1' ? (
              <span className="rounded border border-border bg-surface-200 px-1.5 py-0.5 text-xs text-text-secondary">
                Fast routing
              </span>
            ) : null}
            <span className="inline-flex items-center gap-1 text-xs text-text-dim">
              <TierIcon tier={model.tier} />
              <span>{TIER_LABELS[model.tier] ?? model.tier}</span>
            </span>
          </div>
          {model.description && (
            <p className="mt-0.5 line-clamp-1 text-xs text-text-dim">{model.description}</p>
          )}
          <div className="mt-1 flex items-center gap-2.5 text-xs text-text-muted tabular-nums">
            {model.maxTokens && <span>Context {Math.round(model.maxTokens / 1000)}k</span>}
            {isByok ? (
              <span className="text-warning-fg">Personal API key required</span>
            ) : (
              priceLabel && <span>{priceLabel}</span>
            )}
          </div>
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
        className={`inline-flex h-10 min-w-10 sm:h-8 sm:min-w-8 shrink-0 items-center justify-center gap-1 rounded-lg border px-2 text-xs font-medium transition-colors motion-reduce:transition-none focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent/40 ${
          isOpen
            ? 'border-border-strong bg-surface-200 text-text'
            : 'border-transparent bg-transparent text-text-secondary hover:border-border hover:bg-surface-hover hover:text-text'
        }`}
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        aria-label={`Select model: ${activeModel.name}`}
        title={`Model: ${activeModel.name}`}
        data-testid="chat-model-selector-trigger"
      >
        <TierIcon tier={activeModel.tier} className="shrink-0 text-text-muted" />
        <span className="hidden max-w-[136px] truncate font-medium text-text sm:inline">
          {compactModelName(activeModel.name)}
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
          className={`fixed left-3 right-3 bottom-24 z-50 max-h-[65vh] overflow-y-auto sm:absolute sm:left-0 sm:right-auto sm:max-h-[70vh] ${panelPosition} sm:w-96 rounded-xl border border-border bg-surface-elevated p-3 shadow-elevated`}
        >
          <div className="mb-2 flex items-center justify-between border-b border-border-subtle pb-2">
            <div>
              <h2 className="text-xs font-semibold text-text">Models</h2>
              <p className="text-xs text-text-muted">Choose the model for this chat.</p>
            </div>
            {isLoading && <span className="text-xs text-text-dim">Syncing…</span>}
          </div>

          <div className="mb-2.5 flex gap-1 rounded-lg border border-border-subtle bg-surface-100 p-0.5">
            {(['all', 'fast', 'balanced', 'powerful'] as const).map((tier) => (
              <button
                key={tier}
                type="button"
                onClick={() => setFilterTier(tier)}
                className={`inline-flex flex-1 items-center justify-center gap-1 rounded-md py-1 text-xs font-medium transition-colors ${
                  filterTier === tier
                    ? 'border border-border bg-surface-elevated text-text'
                    : 'border border-transparent text-text-muted hover:text-text'
                }`}
              >
                {tier === 'all' ? (
                  'All'
                ) : (
                  <>
                    <TierIcon tier={tier} />
                    <span>{TIER_LABELS[tier]}</span>
                  </>
                )}
              </button>
            ))}
          </div>

          <div className="max-h-64 space-y-3 overflow-y-auto pr-0.5" role="listbox">
            {readyModels.length > 0 && (
              <div>
                <div className="mb-1.5 flex items-center gap-1.5 px-1 text-xs font-medium text-success-fg">
                  <span className="h-1.5 w-1.5 rounded-full bg-success" aria-hidden="true" />
                  Ready to use
                </div>
                <div className="space-y-1.5">
                  {readyModels.map((model) => renderModelOption(model, false))}
                </div>
              </div>
            )}

            {byokModels.length > 0 && (
              <div>
                <div className="mb-1.5 flex items-center gap-1.5 px-1 text-xs font-medium text-warning-fg">
                  <span className="h-1.5 w-1.5 rounded-full bg-warning" aria-hidden="true" />
                  Bring your own key (BYOK)
                </div>
                <div className="space-y-1.5">
                  {byokModels.map((model) => renderModelOption(model, true))}
                </div>
              </div>
            )}
          </div>

          {workspaceId && (
            <div className="mt-2.5 border-t border-border-subtle pt-2">
              <Link
                href={`/workspace/${workspaceId}/settings?tab=byok`}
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
