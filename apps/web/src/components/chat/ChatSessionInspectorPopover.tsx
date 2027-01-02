'use client';

import React, { useEffect, useRef, useState } from 'react';
import { ChevronRightIcon, DatabaseIcon, XIcon } from '@vaeloom/ui-kit';
import { ContextWindowGauge } from './ContextWindowGauge';

export interface ChatSessionInspectorPopoverProps {
  totalTokens?: number;
  maxTokens?: number;
  modelId: string;
  modelName?: string;
  durableMode: boolean;
  onDurableModeChange: (v: boolean) => void;
  durableUnavailable?: boolean;
  onCompact?: () => void;
  isCompacting?: boolean;
  onToggleMemoryDrawer?: () => void;
  placement?: 'up' | 'down';
}

const RING_RADIUS = 6;
const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS;

export function ChatSessionInspectorPopover({
  totalTokens = 0,
  maxTokens,
  modelId,
  modelName,
  durableMode,
  onDurableModeChange,
  durableUnavailable = false,
  onCompact,
  isCompacting = false,
  onToggleMemoryDrawer,
  placement = 'up',
}: ChatSessionInspectorPopoverProps): React.JSX.Element {
  const [open, setOpen] = useState(false);
  const popoverRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  const hasKnownLimit = typeof maxTokens === 'number' && maxTokens > 0;
  const safeMax = hasKnownLimit ? maxTokens : 0;
  const pct = hasKnownLimit
    ? Math.min(100, Math.max(0, Math.round((totalTokens / safeMax) * 100)))
    : 0;
  const strokeOffset = RING_CIRCUMFERENCE * (1 - pct / 100);
  const ringStrokeClass =
    hasKnownLimit && pct >= 75
      ? 'text-error'
      : hasKnownLimit && pct >= 60
        ? 'text-warning'
        : 'text-text-secondary';

  useEffect(() => {
    if (!open) return;
    const handleClick = (e: MouseEvent) => {
      if (popoverRef.current && !popoverRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', handleClick);
    document.addEventListener('keydown', handleKey);
    return () => {
      document.removeEventListener('mousedown', handleClick);
      document.removeEventListener('keydown', handleKey);
    };
  }, [open]);

  const panelPosition =
    placement === 'up'
      ? 'sm:bottom-full sm:mb-2 sm:top-auto'
      : 'sm:top-full sm:mt-2 sm:bottom-auto';

  return (
    <div className="relative inline-flex items-center" ref={popoverRef}>
      <button
        ref={triggerRef}
        type="button"
        aria-label="Session Controls"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen((prev) => !prev)}
        className={`inline-flex h-10 min-w-10 sm:h-8 sm:min-w-8 shrink-0 items-center justify-center gap-1.5 rounded-lg border px-2 text-xs transition-colors motion-reduce:transition-none focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent/40 ${
          open
            ? 'border-border-strong bg-surface-200 text-text'
            : 'border-transparent bg-transparent text-text-secondary hover:border-border hover:bg-surface-hover hover:text-text'
        }`}
        title={
          hasKnownLimit
            ? `Context window ${pct}% used (${totalTokens.toLocaleString()} / ${safeMax.toLocaleString()} tokens)`
            : 'Context window limit unknown for this model'
        }
      >
        <svg className="h-4 w-4 -rotate-90 shrink-0" viewBox="0 0 16 16" aria-hidden="true">
          <circle
            cx="8"
            cy="8"
            r={RING_RADIUS}
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            className="text-border-strong"
          />
          {hasKnownLimit && (
            <circle
              cx="8"
              cy="8"
              r={RING_RADIUS}
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeDasharray={RING_CIRCUMFERENCE}
              strokeDashoffset={strokeOffset}
              strokeLinecap="round"
              className={ringStrokeClass}
            />
          )}
        </svg>
        <span className="hidden text-xs tabular-nums sm:inline">
          {hasKnownLimit ? `${pct}%` : '—'}
        </span>
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Session and Context Controls"
          className={`fixed left-3 right-3 bottom-24 z-50 max-h-[65vh] overflow-y-auto sm:absolute sm:left-auto sm:right-0 sm:max-h-[70vh] ${panelPosition} sm:w-80 rounded-xl border border-border bg-surface-elevated p-4 shadow-elevated`}
        >
          <div className="mb-3 flex items-center justify-between border-b border-border-subtle pb-2.5">
            <div className="min-w-0">
              <h3 className="text-xs font-semibold text-text">Context &amp; session</h3>
              <p className="mt-0.5 truncate text-xs text-text-muted">{modelName || modelId}</p>
            </div>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="rounded p-1 text-text-dim transition-colors hover:bg-surface-hover hover:text-text"
              aria-label="Close session controls"
            >
              <XIcon size={14} aria-hidden="true" />
            </button>
          </div>

          <div className="mb-4 space-y-2">
            <span className="text-xs font-medium text-text-muted">Context window</span>
            <div className="rounded-lg border border-border-subtle bg-surface-100 p-2">
              <ContextWindowGauge
                totalTokens={totalTokens}
                maxTokens={hasKnownLimit ? safeMax : undefined}
                modelId={modelId}
                onCompact={onCompact}
                isCompacting={isCompacting}
              />
            </div>
          </div>

          <div className="space-y-3 border-t border-border-subtle pt-2">
            <label
              className={`flex items-center justify-between rounded-lg p-2 transition-colors ${
                durableUnavailable
                  ? 'cursor-not-allowed opacity-60'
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
                className="flex w-full items-center justify-between rounded-lg border border-border bg-surface-100 p-2 text-left transition-colors hover:bg-surface-hover"
              >
                <div className="flex items-center gap-2">
                  <DatabaseIcon size={14} className="text-domain-memory" aria-hidden="true" />
                  <span className="text-xs font-medium text-text">Memory Vault drawer</span>
                </div>
                <ChevronRightIcon size={14} className="text-text-dim" aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
