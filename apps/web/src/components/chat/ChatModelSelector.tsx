'use client';

import React, { useEffect, useRef, useState } from 'react';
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
  temperature: number;
  onTemperatureChange: (temp: number) => void;
  defaultOpen?: boolean;
}

const TIER_LABELS: Record<ModelTier, string> = {
  fast: 'Fast',
  balanced: 'Balanced',
  powerful: 'Powerful',
};

function TierIcon({ tier, className = '' }: { tier: ModelTier; className?: string }) {
  if (tier === 'fast') return <ZapIcon size={12} className={className} aria-hidden="true" />;
  if (tier === 'balanced') {
    return <SparklesIcon size={12} className={className} aria-hidden="true" />;
  }
  return <CpuIcon size={12} className={className} aria-hidden="true" />;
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
  temperature,
  onTemperatureChange,
  defaultOpen = false,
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
      provider: 'openai' as const,
      tier: 'fast' as const,
      maxTokens: 128000,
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
        className={`w-full text-left p-2.5 rounded-lg border transition-colors flex items-start justify-between gap-2 ${
          isSelected
            ? 'border-border-strong bg-surface-hover'
            : 'border-border/70 bg-surface hover:border-border-strong hover:bg-surface-hover'
        }`}
        data-testid={`model-option-${model.id}`}
      >
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="text-xs font-medium text-text">{model.name}</span>
            <span className="inline-block text-[10px] font-mono px-1.5 py-0.5 rounded border border-border bg-surface-200 text-text-secondary">
              {model.provider}
            </span>
            {isByok ? (
              <span className="inline-flex items-center gap-1 text-[10px] font-mono px-1.5 py-0.5 rounded border border-warning/30 bg-warning/10 text-warning-fg">
                <KeyIcon size={10} aria-hidden="true" />
                BYOK
              </span>
            ) : model.cognitiveRole === 'system1' ? (
              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-border bg-surface-200 text-text-secondary">
                Fast routing
              </span>
            ) : null}
            <span className="inline-flex items-center gap-1 text-[10px] text-text-dim">
              <TierIcon tier={model.tier} />
              <span>{TIER_LABELS[model.tier] ?? model.tier}</span>
            </span>
          </div>
          {model.description && (
            <p className="text-[11px] text-text-dim line-clamp-1 mt-0.5">{model.description}</p>
          )}
          <div className="flex items-center gap-2.5 mt-1 text-[10px] text-text-muted tabular-nums">
            {model.maxTokens && <span>Context {Math.round(model.maxTokens / 1000)}k</span>}
            {isByok ? (
              <span className="text-warning-fg">Personal API key required</span>
            ) : (
              priceLabel && <span>{priceLabel}</span>
            )}
          </div>
        </div>
        {isSelected && (
          <CheckIcon size={14} className="text-success-fg shrink-0 mt-0.5" aria-hidden="true" />
        )}
      </button>
    );
  };

  return (
    <div className="relative inline-block text-left" ref={containerRef}>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setIsOpen((prev) => !prev)}
        className="inline-flex items-center gap-1 sm:gap-1.5 rounded-lg border border-border bg-surface-100 px-1.5 sm:px-2.5 py-1 text-xs font-medium text-text hover:bg-surface-hover hover:border-border-strong transition-colors motion-reduce:transition-none focus:outline-hidden focus:ring-1 focus:ring-action"
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        aria-label={`Select model: ${activeModel.name}`}
        data-testid="chat-model-selector-trigger"
      >
        <TierIcon tier={activeModel.tier} className="text-text-muted shrink-0" />
        <span className="font-medium text-text truncate max-w-[72px] sm:max-w-[160px]">
          {activeModel.name}
        </span>
        <ChevronDownIcon
          size={12}
          className={`text-text-muted transition-transform duration-150 ${isOpen ? 'rotate-180' : ''}`}
          aria-hidden="true"
        />
      </button>

      {isOpen && (
        <div
          role="dialog"
          aria-label="Model selection"
          data-testid="chat-model-selector-popover"
          className="absolute right-0 sm:right-0 mt-2 w-80 max-w-[calc(100vw-1.5rem)] sm:w-96 rounded-xl border border-border bg-surface-elevated p-3 shadow-elevated z-50"
        >
          <div className="flex items-center justify-between border-b border-border-subtle pb-2 mb-2">
            <div>
              <h2 className="text-xs font-semibold text-text">Models</h2>
              <p className="text-[11px] text-text-muted">
                Choose the model and response style for this chat.
              </p>
            </div>
            {isLoading && <span className="text-[10px] text-text-dim">Syncing…</span>}
          </div>

          {/* Tier Filter Tabs */}
          <div className="flex gap-1 p-0.5 rounded-lg bg-surface-100 border border-border/60 mb-2.5">
            {(['all', 'fast', 'balanced', 'powerful'] as const).map((tier) => (
              <button
                key={tier}
                type="button"
                onClick={() => setFilterTier(tier)}
                className={`flex-1 inline-flex items-center justify-center gap-1 py-1 text-[11px] font-medium rounded-md transition-colors ${
                  filterTier === tier
                    ? 'bg-surface-elevated text-text border border-border/70'
                    : 'text-text-muted hover:text-text border border-transparent'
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

          {/* Models List */}
          <div className="max-h-64 overflow-y-auto space-y-3 pr-0.5" role="listbox">
            {readyModels.length > 0 && (
              <div>
                <div className="text-[11px] font-medium text-success-fg px-1 mb-1.5 flex items-center gap-1.5">
                  <span className="w-1.5 h-1.5 rounded-full bg-success" aria-hidden="true" />
                  Ready to use
                </div>
                <div className="space-y-1.5">
                  {readyModels.map((model) => renderModelOption(model, false))}
                </div>
              </div>
            )}

            {byokModels.length > 0 && (
              <div>
                <div className="text-[11px] font-medium text-warning-fg px-1 mb-1.5 flex items-center gap-1.5">
                  <span className="w-1.5 h-1.5 rounded-full bg-warning" aria-hidden="true" />
                  Bring your own key (BYOK)
                </div>
                <div className="space-y-1.5">
                  {byokModels.map((model) => renderModelOption(model, true))}
                </div>
              </div>
            )}
          </div>

          {/* Temperature Slider */}
          <div className="mt-3 pt-2.5 border-t border-border-subtle">
            <div className="flex items-center justify-between text-[11px] mb-1">
              <span className="font-medium text-text">Response temperature</span>
              <span className="font-mono text-text-muted font-medium tabular-nums">
                {temperature.toFixed(2)}
              </span>
            </div>
            <input
              type="range"
              min="0"
              max="1"
              step="0.05"
              value={temperature}
              onChange={(e) => onTemperatureChange(parseFloat(e.target.value))}
              className="w-full accent-action cursor-pointer h-1.5 bg-surface-200 rounded-lg"
              aria-label="Temperature slider"
            />
            <div className="flex justify-between items-center mt-1 text-[10px] text-text-dim">
              <button
                type="button"
                onClick={() => onTemperatureChange(0.2)}
                className="hover:text-text transition-colors"
              >
                Precise (0.2)
              </button>
              <button
                type="button"
                onClick={() => onTemperatureChange(0.7)}
                className="hover:text-text transition-colors"
              >
                Balanced (0.7)
              </button>
              <button
                type="button"
                onClick={() => onTemperatureChange(0.9)}
                className="hover:text-text transition-colors"
              >
                Creative (0.9)
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
