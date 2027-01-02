'use client';

import React, { useEffect, useRef, useState } from 'react';
import { CheckIcon, ChevronDownIcon, ZapIcon } from '@vaeloom/ui-kit';
import { useAppMode } from '@/hooks/useAppMode';
import type { ReasoningEffort } from './types';

export interface ChatStylePopoverProps {
  temperature: number;
  onTemperatureChange: (temp: number) => void;
  supportsReasoningEffort?: boolean;
  reasoningEffort?: ReasoningEffort;
  onReasoningEffortChange?: (effort: ReasoningEffort) => void;
  placement?: 'up' | 'down';
}

const STYLE_PRESETS = [
  {
    id: 'precise',
    label: 'Precise',
    value: 0.2,
    description: 'Focused, consistent answers',
  },
  {
    id: 'balanced',
    label: 'Balanced',
    value: 0.7,
    description: 'Natural, versatile replies',
  },
  {
    id: 'creative',
    label: 'Creative',
    value: 0.9,
    description: 'More varied phrasing and ideas',
  },
] as const;

const EFFORT_OPTIONS: ReadonlyArray<{ id: ReasoningEffort; label: string }> = [
  { id: 'auto', label: 'Auto' },
  { id: 'low', label: 'Low' },
  { id: 'medium', label: 'Medium' },
  { id: 'high', label: 'High' },
];

export function styleLabelForTemp(temp: number): string {
  if (temp <= 0.35) return 'Precise';
  if (temp >= 0.8) return 'Creative';
  return 'Balanced';
}

export function ChatStylePopover({
  temperature,
  onTemperatureChange,
  supportsReasoningEffort = false,
  reasoningEffort = 'auto',
  onReasoningEffortChange,
  placement = 'up',
}: ChatStylePopoverProps): React.JSX.Element {
  const { mode } = useAppMode();
  const isDevMode = mode === 'developer';
  const [open, setOpen] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(isDevMode);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (isDevMode) setAdvancedOpen(true);
  }, [isDevMode]);

  useEffect(() => {
    if (!open) return;
    const onOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', onOutside);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onOutside);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const activeLabel = styleLabelForTemp(temperature);
  const panelPosition =
    placement === 'up'
      ? 'sm:bottom-full sm:mb-2 sm:top-auto'
      : 'sm:top-full sm:mt-2 sm:bottom-auto';

  return (
    <div className="relative inline-flex items-center" ref={containerRef}>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`Response style: ${activeLabel}`}
        title={`Response style: ${activeLabel}`}
        data-testid="chat-style-popover-trigger"
        className={`inline-flex h-10 min-w-10 sm:h-8 sm:min-w-8 items-center justify-center gap-1 rounded-lg border px-2 text-xs font-medium transition-colors motion-reduce:transition-none shrink-0 focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent/40 ${
          open
            ? 'border-border-strong bg-surface-200 text-text'
            : 'border-transparent bg-transparent text-text-secondary hover:border-border hover:bg-surface-hover hover:text-text'
        }`}
      >
        <ZapIcon size={14} className="shrink-0 text-text-muted" aria-hidden="true" />
        <span className="hidden xl:inline whitespace-nowrap">{activeLabel}</span>
        <ChevronDownIcon
          size={12}
          className={`hidden xl:inline text-text-dim transition-transform duration-150 ${open ? 'rotate-180' : ''}`}
          aria-hidden="true"
        />
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Response style"
          data-testid="chat-style-popover"
          className={`fixed left-3 right-3 bottom-24 z-50 max-h-[65vh] overflow-y-auto sm:absolute sm:left-auto sm:right-0 sm:max-h-[70vh] ${panelPosition} sm:w-64 rounded-xl border border-border bg-surface-elevated p-3 shadow-elevated`}
        >
          <div className="border-b border-border-subtle pb-2 mb-2">
            <h2 className="text-xs font-semibold text-text">Response style</h2>
            <p className="text-xs text-text-muted mt-0.5">How focused or creative replies are.</p>
          </div>

          <div className="space-y-1">
            {STYLE_PRESETS.map((preset) => {
              const selected = Math.abs(temperature - preset.value) < 0.05;
              return (
                <button
                  key={preset.id}
                  type="button"
                  aria-pressed={selected}
                  onClick={() => onTemperatureChange(preset.value)}
                  className={`w-full flex items-center justify-between gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors ${
                    selected
                      ? 'border-border-strong bg-surface-hover text-text'
                      : 'border-transparent bg-transparent text-text-secondary hover:bg-surface-hover hover:text-text'
                  }`}
                >
                  <div>
                    <div className="text-xs font-medium text-text">{preset.label}</div>
                    <div className="text-xs text-text-dim">{preset.description}</div>
                  </div>
                  {selected && (
                    <CheckIcon size={14} className="text-text shrink-0" aria-hidden="true" />
                  )}
                </button>
              );
            })}
          </div>

          {supportsReasoningEffort && onReasoningEffortChange && (
            <div
              className="mt-3 pt-2.5 border-t border-border-subtle"
              data-testid="chat-effort-section"
            >
              <div className="flex items-center justify-between text-xs mb-1.5">
                <span className="font-medium text-text-secondary">Effort</span>
                <span className="text-text-dim">Auto adapts to task</span>
              </div>
              <div className="grid grid-cols-4 gap-1 rounded-lg border border-border-subtle bg-surface-100 p-0.5">
                {EFFORT_OPTIONS.map((opt) => {
                  const active = reasoningEffort === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      aria-pressed={active}
                      onClick={() => onReasoningEffortChange(opt.id)}
                      className={`rounded-md py-1 text-xs font-medium transition-colors ${
                        active
                          ? 'border border-border bg-surface-elevated text-text'
                          : 'border border-transparent text-text-muted hover:text-text'
                      }`}
                    >
                      {opt.label}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          <div className="mt-3 pt-2.5 border-t border-border-subtle">
            <button
              type="button"
              onClick={() => setAdvancedOpen((prev) => !prev)}
              aria-expanded={advancedOpen}
              data-testid="chat-style-advanced-toggle"
              className="flex w-full items-center justify-between text-xs font-medium text-text-secondary hover:text-text transition-colors"
            >
              <span>Advanced</span>
              <ChevronDownIcon
                size={12}
                className={`text-text-dim transition-transform duration-150 ${advancedOpen ? 'rotate-180' : ''}`}
                aria-hidden="true"
              />
            </button>

            {advancedOpen && (
              <div className="mt-2.5" data-testid="chat-style-advanced-panel">
                <div className="flex items-center justify-between text-xs mb-1.5">
                  <label
                    htmlFor="chat-temperature-slider"
                    className="font-medium text-text-secondary"
                  >
                    Temperature
                  </label>
                  <span className="text-text tabular-nums">{temperature.toFixed(2)}</span>
                </div>
                <input
                  id="chat-temperature-slider"
                  type="range"
                  min="0"
                  max="1"
                  step="0.05"
                  value={temperature}
                  onChange={(e) => onTemperatureChange(parseFloat(e.target.value))}
                  className="w-full accent-action cursor-pointer h-1.5 bg-surface-200 rounded-lg"
                  aria-label="Temperature slider"
                />
                <p className="mt-1.5 text-xs text-text-dim">
                  Lower values stay consistent; higher values add variety.
                </p>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
