'use client';

import React, { useEffect, useRef } from 'react';
import { BrainIcon, DatabaseIcon, FileTextIcon, ShieldIcon, XIcon } from '@vaeloom/ui-kit';
import type { GroundingDossier } from './types';

export interface GroundingDossierModalProps {
  isOpen: boolean;
  onClose: () => void;
  dossier: GroundingDossier | undefined;
  agentName?: string;
}

export function GroundingDossierModal({
  isOpen,
  onClose,
  dossier,
  agentName,
}: GroundingDossierModalProps) {
  const modalRef = useRef<HTMLDivElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    closeButtonRef.current?.focus();
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const memories = dossier?.memories || [];
  const tokenEstimate = dossier?.contextTokenEstimate;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-overlay/60"
      role="dialog"
      aria-modal="true"
      aria-labelledby="dossier-title"
    >
      <div
        ref={modalRef}
        className="w-full max-w-2xl bg-surface-elevated border border-border rounded-xl shadow-elevated overflow-hidden flex flex-col max-h-[85vh]"
      >
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-border-subtle bg-surface">
          <div className="flex items-center gap-2.5">
            <div className="p-1.5 rounded-lg bg-surface-200 text-success-fg border border-border">
              <ShieldIcon size={16} aria-hidden="true" />
            </div>
            <div>
              <h2
                id="dossier-title"
                className="text-sm font-semibold text-text flex items-center gap-2"
              >
                Sources &amp; context
                {agentName && (
                  <span className="text-xs px-2 py-0.5 rounded-full bg-surface-200 text-text-secondary font-normal">
                    @{agentName}
                  </span>
                )}
              </h2>
              <p className="text-xs text-text-muted">
                Sources checked before generating this reply.
              </p>
            </div>
          </div>
          <button
            ref={closeButtonRef}
            onClick={onClose}
            className="p-1.5 rounded-lg text-text-muted hover:text-text hover:bg-surface-hover transition-colors"
            aria-label="Close sources dialog"
          >
            <XIcon size={16} aria-hidden="true" />
          </button>
        </div>

        {/* Precedence Note */}
        <div className="px-6 py-2.5 bg-surface-100 border-b border-border-subtle text-xs text-info-fg flex items-center justify-between gap-3">
          <span>
            Sources checked before answering: workspace documents take priority over saved notes.
          </span>
          {typeof tokenEstimate === 'number' && (
            <span className="font-mono text-[11px] text-text-muted shrink-0 tabular-nums">
              ~{tokenEstimate.toLocaleString()} tokens
            </span>
          )}
        </div>

        {/* Content list */}
        <div className="p-6 overflow-y-auto space-y-3 flex-1">
          {memories.length === 0 ? (
            <div className="py-12 text-center text-text-muted text-sm">
              <DatabaseIcon size={28} className="mx-auto mb-2 text-text-dim" aria-hidden="true" />
              <p>No workspace documents or saved notes were used for this reply.</p>
              <p className="text-xs text-text-dim mt-1">
                The model answered using its general knowledge.
              </p>
            </div>
          ) : (
            memories.map((item, idx) => {
              const isVaultDoc = item.source === 'vault' || item.type === 'document';
              const Icon = isVaultDoc ? FileTextIcon : BrainIcon;
              const sourceLabel = isVaultDoc ? 'Document' : 'Memory';
              const scorePct = Math.round((Number(item.score) || 0) * 100);

              return (
                <div
                  key={item.id || idx}
                  className="p-4 rounded-lg bg-surface border border-border space-y-2.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <div className="p-1 rounded bg-surface-200 text-text-secondary border border-border shrink-0">
                        <Icon size={14} aria-hidden="true" />
                      </div>
                      <span className="text-xs font-semibold text-text truncate">{item.title}</span>
                      <span className="text-[11px] px-1.5 py-0.5 rounded bg-surface-200 text-text-secondary border border-border shrink-0">
                        {sourceLabel}
                      </span>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      <span className="text-[11px] font-mono text-success-fg bg-success/10 px-1.5 py-0.5 rounded border border-success/20 font-medium tabular-nums">
                        {scorePct}% match
                      </span>
                      {item.updatedAt && (
                        <span className="text-[11px] text-text-dim">
                          {new Date(item.updatedAt).toLocaleDateString()}
                        </span>
                      )}
                    </div>
                  </div>

                  <blockquote className="text-xs text-text font-mono bg-surface-50 p-3 rounded border border-border-subtle whitespace-pre-wrap leading-relaxed">
                    {item.snippet}
                  </blockquote>
                </div>
              );
            })
          )}
        </div>

        {/* Footer */}
        <div className="px-6 py-3 border-t border-border-subtle bg-surface flex items-center justify-between text-xs text-text-muted">
          <span>Scoped to this workspace.</span>
          <button
            onClick={onClose}
            className="px-3 py-1.5 rounded-lg border border-border-strong bg-surface-100 hover:bg-surface-hover text-text text-xs font-medium transition-colors"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
