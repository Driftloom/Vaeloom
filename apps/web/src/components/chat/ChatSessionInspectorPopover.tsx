'use client';

import React, { useEffect, useRef, useState } from 'react';
import { ChevronRightIcon, DatabaseIcon, XIcon } from '@vaeloom/ui-kit';
import { ContextWindowGauge } from './ContextWindowGauge';

export interface ChatSessionInspectorPopoverProps {
  totalTokens?: number;
  maxTokens?: number;
  modelId: string;
  durableMode: boolean;
  onDurableModeChange: (v: boolean) => void;
  durableUnavailable?: boolean;
  onCompact?: () => void;
  isCompacting?: boolean;
  onToggleMemoryDrawer?: () => void;
  agentCount: number | null;
}

function formatTokens(count: number): string {
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M`;
  if (count >= 1_000) return `${(count / 1_000).toFixed(1)}k`;
  return String(count);
}

export function ChatSessionInspectorPopover({
  totalTokens = 0,
  maxTokens = 32768,
  modelId,
  durableMode,
  onDurableModeChange,
  durableUnavailable = false,
  onCompact,
  isCompacting = false,
  onToggleMemoryDrawer,
  agentCount,
}: ChatSessionInspectorPopoverProps): React.JSX.Element {
  const [open, setOpen] = useState(false);
  const popoverRef = useRef<HTMLDivElement>(null);

  const safeMax = Math.max(1, maxTokens);
  const pct = Math.min(100, Math.max(0, Math.round((totalTokens / safeMax) * 100)));

  // Close on outside click
  useEffect(() => {
    if (!open) return;
    const handleClick = (e: MouseEvent) => {
      if (popoverRef.current && !popoverRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', handleClick);
    document.addEventListener('keydown', handleKey);
    return () => {
      document.removeEventListener('mousedown', handleClick);
      document.removeEventListener('keydown', handleKey);
    };
  }, [open]);

  return (
    <div className="relative inline-flex items-center" ref={popoverRef}>
      <button
        type="button"
        aria-label="Session Controls"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen((prev) => !prev)}
        className={`flex items-center gap-1 sm:gap-1.5 px-2 sm:px-2.5 py-1 rounded-lg border text-xs transition-colors shrink-0 ${
          open
            ? 'border-border-strong bg-surface-200 text-text'
            : 'border-border bg-surface-100 hover:bg-surface-hover text-text-secondary hover:text-text'
        }`}
        title="Session controls, context window usage, and execution settings"
      >
        <span className="flex items-center gap-1 font-mono text-[11px] whitespace-nowrap">
          <span className="font-medium text-text">{formatTokens(totalTokens)}</span>
          <span className="hidden sm:inline text-text-dim">/{formatTokens(safeMax)}</span>
        </span>
        <span className="hidden md:inline text-[11px] text-text-muted tabular-nums">({pct}%)</span>
        <svg
          className={`w-3 h-3 text-text-dim transition-transform duration-200 shrink-0 ${open ? 'rotate-180' : ''}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          aria-hidden="true"
        >
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
        </svg>
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Session and Context Controls"
          className="absolute right-0 top-full mt-2 z-50 w-80 max-w-[calc(100vw-1.5rem)] rounded-xl border border-border bg-surface-elevated p-4 shadow-elevated"
        >
          <div className="flex items-center justify-between border-b border-border-subtle pb-2.5 mb-3">
            <div>
              <h3 className="text-xs font-semibold text-text">Session controls</h3>
              <p className="text-xs text-text-muted mt-0.5">
                Model: <span className="font-mono text-text">{modelId}</span>
              </p>
            </div>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="rounded p-1 text-text-dim hover:text-text hover:bg-surface-hover transition-colors"
              aria-label="Close session controls"
            >
              <XIcon size={14} aria-hidden="true" />
            </button>
          </div>

          {/* Context Window Gauge */}
          <div className="space-y-2 mb-4">
            <span className="text-xs font-medium text-text-muted">Context window</span>
            <div className="p-2 rounded-lg bg-surface-100 border border-border-subtle">
              <ContextWindowGauge
                totalTokens={totalTokens}
                maxTokens={safeMax}
                modelId={modelId}
                onCompact={onCompact}
                isCompacting={isCompacting}
              />
            </div>
          </div>

          {/* Operational Settings */}
          <div className="space-y-3 pt-1 border-t border-border-subtle">
            <label
              className={`flex items-center justify-between rounded-lg p-2 transition-colors ${
                durableUnavailable
                  ? 'opacity-60 cursor-not-allowed'
                  : 'cursor-pointer hover:bg-surface-hover'
              }`}
            >
              <div className="pr-2">
                <div className="text-xs font-medium text-text">Keep running across refreshes</div>
                <div className="text-xs text-text-muted">
                  {durableUnavailable
                    ? 'Background workflow service is unavailable right now.'
                    : 'Saves longer runs server-side so you can reload safely.'}
                </div>
              </div>
              <input
                type="checkbox"
                checked={durableUnavailable ? false : durableMode}
                disabled={durableUnavailable}
                onChange={(e) => onDurableModeChange(e.target.checked)}
                className="h-4 w-4 rounded accent-action cursor-pointer disabled:cursor-not-allowed"
                aria-label="Durable Mode"
              />
            </label>

            {onToggleMemoryDrawer && (
              <button
                type="button"
                onClick={() => {
                  onToggleMemoryDrawer();
                  setOpen(false);
                }}
                className="w-full flex items-center justify-between p-2 rounded-lg bg-surface-100 hover:bg-surface-hover text-left border border-border transition-colors"
              >
                <div className="flex items-center gap-2">
                  <DatabaseIcon size={14} className="text-domain-memory" aria-hidden="true" />
                  <span className="text-xs font-medium text-text">Memory Vault drawer</span>
                </div>
                <ChevronRightIcon size={14} className="text-text-dim" aria-hidden="true" />
              </button>
            )}

            <div className="flex items-center justify-between px-2 pt-2 text-xs text-text-muted border-t border-border-subtle">
              <span>Active agents</span>
              <span className="font-mono text-text">
                {agentCount === null ? 'Loading…' : `${agentCount} ready`}
              </span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
