'use client';

import React, { useEffect, useMemo, useRef, useState } from 'react';
import { CheckIcon, ChevronDownIcon, UsersIcon } from '@vaeloom/ui-kit';
import type { CatalogAgent } from '@/lib/api-client';
import { SPECIALIST_AGENTS, SQUAD_PRESETS } from './squad-presets';

export interface ChatSquadPopoverProps {
  selectedSquad: string[];
  onToggleAgent: (agentId: string) => void;
  onSelectSquad: (squad: string[]) => void;
  catalog?: CatalogAgent[];
  defaultOpen?: boolean;
  placement?: 'up' | 'down';
}

export function ChatSquadPopover({
  selectedSquad,
  onToggleAgent,
  onSelectSquad,
  catalog,
  defaultOpen = false,
  placement = 'up',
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

  // Filter specialist display metadata to the live backend catalog when loaded
  // so unconnected connector agents (e.g. Slack) do not appear as runnable.
  const liveAgentIds = useMemo(() => {
    if (!catalog || catalog.length === 0) return null;
    return new Set(catalog.filter((c) => c.isCanonical).map((c) => c.name));
  }, [catalog]);

  const agents = useMemo(() => {
    if (!catalog || catalog.length === 0) return SPECIALIST_AGENTS;
    const byId = new Map(SPECIALIST_AGENTS.map((a) => [a.id, a]));
    const filtered = SPECIALIST_AGENTS.filter((a) => liveAgentIds?.has(a.id));
    for (const c of catalog) {
      if (!c.isCanonical || c.name === 'conversation' || byId.has(c.name)) continue;
      filtered.push({
        id: c.name,
        name: c.name.replace(/_/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase()),
        role: c.mission || 'Specialist agent',
        color: 'rgb(var(--text-dim))',
        badgeClass: 'bg-surface-200 text-text-secondary border-border',
        description: c.mission || '',
      });
    }
    return filtered;
  }, [catalog, liveAgentIds]);

  const presets = useMemo(() => {
    if (!liveAgentIds) return SQUAD_PRESETS;
    return SQUAD_PRESETS.map((preset) => ({
      ...preset,
      agentIds: preset.agentIds.filter((id) => liveAgentIds.has(id)),
    })).filter((preset) => preset.agentIds.length >= 2);
  }, [liveAgentIds]);

  const count = selectedSquad.length;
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
        aria-label={count > 0 ? `Squad: ${count} selected` : 'Select agent squad'}
        title={count > 0 ? `Squad (${count} specialists)` : 'Run multiple specialists'}
        data-testid="chat-squad-popover-trigger"
        className={`inline-flex h-10 min-w-10 sm:h-8 sm:min-w-8 shrink-0 items-center justify-center gap-1 rounded-lg border px-2 text-xs font-medium transition-colors motion-reduce:transition-none focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent/40 ${
          count > 0 || open
            ? 'border-border-strong bg-surface-200 text-text'
            : 'border-transparent bg-transparent text-text-secondary hover:border-border hover:bg-surface-hover hover:text-text'
        }`}
      >
        <UsersIcon size={14} className="shrink-0 text-text-muted" aria-hidden="true" />
        <span className="hidden whitespace-nowrap xl:inline">
          {count > 0 ? `Squad (${count})` : 'Squad'}
        </span>
        {count > 0 && <span className="text-xs tabular-nums xl:hidden">{count}</span>}
        <ChevronDownIcon
          size={12}
          className={`hidden text-text-dim transition-transform duration-150 xl:inline ${open ? 'rotate-180' : ''}`}
          aria-hidden="true"
        />
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Agent squad"
          data-testid="chat-squad-popover"
          className={`fixed left-3 right-3 bottom-24 z-50 max-h-[65vh] overflow-y-auto sm:absolute sm:left-0 sm:right-auto sm:max-h-[70vh] ${panelPosition} sm:w-80 rounded-xl border border-border bg-surface-elevated p-3 shadow-elevated`}
        >
          <div className="mb-2.5 flex items-center justify-between border-b border-border-subtle pb-2">
            <div>
              <h2 className="text-xs font-semibold text-text">Agent squad</h2>
              <p className="text-xs text-text-muted">Run 2+ specialists on the same turn.</p>
            </div>
            {count > 0 && (
              <button
                type="button"
                onClick={() => onSelectSquad([])}
                className="text-xs text-text-muted hover:text-text"
              >
                Clear
              </button>
            )}
          </div>

          <div className="mb-2.5 flex flex-wrap gap-1.5">
            {presets.map((preset) => {
              const isMatch =
                preset.agentIds.length === selectedSquad.length &&
                preset.agentIds.every((id) => selectedSquad.includes(id));
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => onSelectSquad([...preset.agentIds])}
                  className={`rounded-md border px-2 py-1 text-xs font-medium transition-colors ${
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

          <div className="max-h-60 divide-y divide-border-subtle overflow-y-auto">
            {agents.map((agent) => {
              const active = selectedSquad.includes(agent.id);
              return (
                <button
                  key={agent.id}
                  type="button"
                  onClick={() => onToggleAgent(agent.id)}
                  aria-pressed={active}
                  data-testid={`squad-popover-toggle-${agent.id}`}
                  className="flex w-full items-center justify-between gap-2 rounded-md px-1.5 py-2 text-left transition-colors hover:bg-surface-hover"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      className="h-2 w-2 shrink-0 rounded-full"
                      style={{ backgroundColor: agent.color }}
                      aria-hidden="true"
                    />
                    <div className="min-w-0">
                      <div className="truncate text-xs font-medium text-text">{agent.name}</div>
                      <div className="truncate text-xs text-text-dim">{agent.role}</div>
                    </div>
                  </div>
                  <span
                    className={`inline-flex h-4 w-4 shrink-0 items-center justify-center rounded border ${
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
