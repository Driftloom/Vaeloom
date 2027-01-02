'use client';

import React from 'react';
import { ZapIcon } from '@vaeloom/ui-kit';

export interface ContextWindowGaugeProps {
  totalTokens: number;
  maxTokens?: number;
  modelId: string;
  onCompact?: () => void;
  isCompacting?: boolean;
}

const ScissorsIcon: React.FC<{ className?: string }> = ({ className = '' }) => (
  <svg
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    aria-hidden="true"
  >
    <circle cx="6" cy="6" r="3" />
    <circle cx="6" cy="18" r="3" />
    <line x1="20" y1="4" x2="8.12" y2="15.88" />
    <line x1="14.47" y1="14.48" x2="20" y2="20" />
    <line x1="8.12" y1="8.12" x2="12" y2="12" />
  </svg>
);

function formatTokens(count: number): string {
  if (count >= 1_000_000) {
    return `${(count / 1_000_000).toFixed(1)}M`;
  }
  if (count >= 1_000) {
    return `${(count / 1_000).toFixed(1)}k`;
  }
  return String(count);
}

export function ContextWindowGauge({
  totalTokens,
  maxTokens,
  modelId,
  onCompact,
  isCompacting = false,
}: ContextWindowGaugeProps) {
  const hasKnownLimit = typeof maxTokens === 'number' && maxTokens > 0;
  const safeMax = hasKnownLimit ? maxTokens : 0;
  const pct = hasKnownLimit
    ? Math.min(100, Math.max(0, Math.round((totalTokens / safeMax) * 100)))
    : 0;

  // Color thresholds: <60% green, 60-75% amber, >75% red
  let colorClass = 'bg-success';
  let textClass = 'text-text-secondary';
  let badgeBorder = 'border-border';
  let badgeBg = 'bg-surface-100';

  if (hasKnownLimit && pct >= 75) {
    colorClass = 'bg-error';
    textClass = 'text-error-fg';
    badgeBorder = 'border-error/30';
    badgeBg = 'bg-error/10';
  } else if (hasKnownLimit && pct >= 60) {
    colorClass = 'bg-warning';
    textClass = 'text-warning-fg';
    badgeBorder = 'border-warning/30';
    badgeBg = 'bg-warning/10';
  } else if (hasKnownLimit) {
    textClass = 'text-success-fg';
  }

  return (
    <div
      className={`flex items-center gap-2 px-2.5 py-1.5 rounded-lg border text-xs transition-colors ${badgeBorder} ${badgeBg}`}
      title={
        hasKnownLimit
          ? `Context Budget: ${totalTokens.toLocaleString()} / ${safeMax.toLocaleString()} tokens used (${pct}%) on ${modelId}`
          : `Context limit unknown for ${modelId}`
      }
    >
      <div className="flex items-center gap-1.5">
        <ZapIcon size={14} className={textClass} aria-hidden="true" />
        <span className="font-medium tabular-nums text-text">
          {formatTokens(totalTokens)}
          <span className="text-text-muted">
            {hasKnownLimit ? `/${formatTokens(safeMax)}` : ' · limit unknown'}
          </span>
        </span>
      </div>

      {hasKnownLimit && (
        <>
          {/* Progress Track */}
          <div
            className="w-16 h-1.5 rounded-full bg-surface-200 overflow-hidden relative"
            role="progressbar"
            aria-valuenow={pct}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label="Context Window Usage"
          >
            <div
              className={`h-full w-full origin-left rounded-full transition-transform duration-300 ${colorClass}`}
              style={{ transform: `scaleX(${Math.max(0.04, pct / 100)})` }}
            />
          </div>

          <span className={`text-xs font-medium tabular-nums ${textClass}`}>{pct}%</span>
        </>
      )}

      {/* Compaction trigger if available and thread is growing */}
      {onCompact && (
        <button
          type="button"
          onClick={onCompact}
          disabled={isCompacting}
          className={`flex items-center gap-1 px-2 py-0.5 rounded text-xs font-medium transition-colors border ${
            hasKnownLimit && pct >= 60
              ? 'bg-warning/10 hover:bg-warning/20 text-warning-fg border-warning/30'
              : 'bg-surface-200 hover:bg-surface-hover text-text-secondary hover:text-text border-border'
          }`}
          title="Compact older conversation turns into episodic memory"
          aria-label="Compact conversation history"
        >
          <ScissorsIcon className="w-3 h-3" />
          <span>{isCompacting ? 'Compacting…' : 'Compact'}</span>
        </button>
      )}
    </div>
  );
}
