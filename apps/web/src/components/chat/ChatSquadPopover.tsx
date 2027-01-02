'use client';

import React, { useEffect, useRef, useState } from 'react';
import { CheckIcon, ChevronDownIcon, UsersIcon } from '@vaeloom/ui-kit';
import { SPECIALIST_AGENTS, SQUAD_PRESETS } from './ChatAgentSquadSelector';

export interface ChatSquadPopoverProps {
  selectedSquad: string[];
  onToggleAgent: (agentId: string) => void;
  onSelectSquad: (squad: string[]) => void;
  defaultOpen?: boolean;
}

export function ChatSquadPopover({
  selectedSquad,
  onToggleAgent,
  onSelectSquad,
  defaultOpen = false,
}: ChatSquadPopoverProps): React.JSX.Element {
  const [open, setOpen] = useState(defaultOpen);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (defaultOpen) setOpen(true);
  }, [defaultOpen]);

  useEffect(() => {
    if (!open) return;
    function handleClickOutside(e: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        setOpen(false);
        triggerRef.current?.focus();
      }
    }
    document.addEventListener('mousedown', handleClickOutside);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [open]);

  const count = selectedSquad.length;

  return (
    <div className="relative inline-block text-left" ref={containerRef}>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={count > 0 ? `Squad: ${count} selected` : 'Select agent squad'}
        data-testid="chat-squad-popover-trigger"
        className={`inline-flex items-center gap-1 sm:gap-1.5 rounded-lg border px-1.5 sm:px-2.5 py-1 text-xs font-medium transition-colors motion-reduce:transition-none shrink-0 ${
          count > 0
            ? 'border-border-strong bg-surface-200 text-text'
            : 'border-border bg-surface-100 text-text-secondary hover:bg-surface-hover hover:text-text hover:border-border-strong'
        }`}
      >
        <UsersIcon size={13} aria-hidden="true" />
        <span className="hidden sm:inline">{count > 0 ? `Squad (${count})` : 'Squad'}</span>
        {count > 0 && <span className="sm:hidden tabular-nums">{count}</span>}
        <ChevronDownIcon
          size={12}
          className={`hidden sm:inline text-text-muted transition-transform duration-150 ${open ? 'rotate-180' : ''}`}
          aria-hidden="true"
        />
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Agent squad"
          data-testid="chat-squad-popover"
          className="absolute right-0 mt-2 w-80 max-w-[calc(100vw-1.5rem)] rounded-xl border border-border bg-surface-elevated p-3 shadow-elevated z-50"
        >
          <div className="flex items-center justify-between border-b border-border-subtle pb-2 mb-2.5">
            <div>
              <h2 className="text-xs font-semibold text-text">Agent squad</h2>
              <p className="text-[11px] text-text-muted">Run 2+ specialists on the same turn.</p>
            </div>
            {count > 0 && (
              <button
                type="button"
                onClick={() => onSelectSquad([])}
                className="text-[11px] text-text-muted hover:text-text"
              >
                Clear
              </button>
            )}
          </div>

          <div className="flex flex-wrap gap-1 mb-2.5">
            {SQUAD_PRESETS.map((preset) => {
              const isMatch =
                preset.agentIds.length === selectedSquad.length &&
                preset.agentIds.every((id) => selectedSquad.includes(id));
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => onSelectSquad([...preset.agentIds])}
                  className={`px-2 py-1 rounded-md text-[11px] font-medium border transition-colors ${
                    isMatch
                      ? 'border-action bg-action text-action-fg'
                      : 'border-border bg-surface text-text-secondary hover:bg-surface-hover hover:text-text'
                  }`}
                >
                  {preset.label}
                </button>
              );
            })}
          </div>

          <div className="max-h-60 overflow-y-auto divide-y divide-border-subtle">
            {SPECIALIST_AGENTS.map((agent) => {
              const active = selectedSquad.includes(agent.id);
              return (
                <button
                  key={agent.id}
                  type="button"
                  onClick={() => onToggleAgent(agent.id)}
                  aria-pressed={active}
                  data-testid={`squad-popover-toggle-${agent.id}`}
                  className="w-full flex items-center justify-between gap-2 py-2 px-1 text-left hover:bg-surface-hover rounded-md transition-colors"
                >
                  <div className="min-w-0 flex items-center gap-2">
                    <span
                      className="w-2 h-2 rounded-full shrink-0"
                      style={{ backgroundColor: agent.color }}
                      aria-hidden="true"
                    />
                    <div className="min-w-0">
                      <div className="text-xs font-medium text-text truncate">{agent.name}</div>
                      <div className="text-[11px] text-text-dim truncate">{agent.role}</div>
                    </div>
                  </div>
                  <span
                    className={`shrink-0 inline-flex h-4 w-4 items-center justify-center rounded border ${
                      active
                        ? 'border-action bg-action text-action-fg'
                        : 'border-border-control bg-transparent'
                    }`}
                  >
                    {active && <CheckIcon size={11} aria-hidden="true" />}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
