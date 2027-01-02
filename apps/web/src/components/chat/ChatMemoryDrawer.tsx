'use client';

import React, { useEffect, useState } from 'react';
import useSWR from 'swr';
import { AlertTriangleIcon, BrainIcon, DatabaseIcon, PlusIcon, XIcon } from '@vaeloom/ui-kit';
import { api } from '@/lib/api';

export interface MemoryItem {
  id: string;
  type: string;
  title: string;
  content: string;
  domain?: string;
  confidence?: number;
  createdAt?: string;
}

export interface ChatMemoryDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  workspaceId: string;
  onRecallContext?: (contextSnippet: string) => void;
}

/**
 * GET /workspaces/{id}/memories returns a bare `MemoryResponse[]`; older
 * callers wrapped it in `{ memories }` / `{ items }`. Accept both.
 */
export type MemoryDrawerPayload = MemoryItem[] | { memories?: MemoryItem[]; items?: MemoryItem[] };

export function ChatMemoryDrawer({
  isOpen,
  onClose,
  workspaceId,
  onRecallContext,
}: ChatMemoryDrawerProps): React.JSX.Element | null {
  const [search, setSearch] = useState('');

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape' && isOpen) {
        onClose();
      }
    }
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  const { data, isLoading, error, mutate } = useSWR<MemoryDrawerPayload>(
    isOpen && workspaceId ? `/workspaces/${workspaceId}/memories` : null,
    async (url: string) =>
      (await api.get<Record<string, unknown>>(url)) as unknown as MemoryDrawerPayload,
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );

  if (!isOpen) return null;

  const rawList: MemoryItem[] = Array.isArray(data) ? data : (data?.memories ?? data?.items ?? []);
  const filteredMemories = rawList.filter((m) => {
    if (!search.trim()) return true;
    const q = search.toLowerCase();
    return (
      m.title.toLowerCase().includes(q) ||
      m.content.toLowerCase().includes(q) ||
      (m.type && m.type.toLowerCase().includes(q))
    );
  });

  return (
    <div
      className="fixed inset-0 z-50 overflow-hidden bg-overlay/60 flex justify-end"
      data-testid="chat-memory-drawer-backdrop"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md bg-surface-elevated border-l border-border h-full shadow-elevated flex flex-col p-4 space-y-3"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-label="Memory Vault"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-border-subtle pb-3">
          <div className="flex items-center gap-2">
            <DatabaseIcon size={16} className="text-text-muted shrink-0" aria-hidden="true" />
            <div>
              <h2 className="text-sm font-semibold text-text">Memory Vault</h2>
              <p className="text-xs text-text-muted">
                Saved workspace notes that agents can reference.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close memory drawer"
            className="p-1.5 rounded-lg text-text-muted hover:text-text hover:bg-surface-hover transition-colors"
          >
            <XIcon size={15} aria-hidden="true" />
          </button>
        </div>

        {/* Search */}
        <div>
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search saved memories and notes..."
            className="w-full px-3 py-1.5 text-xs bg-surface border border-border rounded-lg text-text placeholder:text-text-dim focus:outline-hidden focus:ring-1 focus:ring-action"
            data-testid="memory-search-input"
          />
        </div>

        {/* Content List */}
        <div className="flex-1 overflow-y-auto space-y-2 pr-1">
          {isLoading && (
            <div className="py-8 text-center text-xs text-text-dim">Loading memories…</div>
          )}

          {!isLoading && error && (
            <div className="py-12 text-center space-y-2" role="alert">
              <AlertTriangleIcon size={20} className="mx-auto text-warning-fg" aria-hidden="true" />
              <p className="text-xs font-medium text-text">Could not load memories</p>
              <p className="mx-auto max-w-xs text-xs text-text-muted">
                The memory service did not respond. Your saved notes may still be safe.
              </p>
              <button
                type="button"
                onClick={() => mutate()}
                className="mt-1 rounded-lg border border-border-strong px-3 py-1.5 text-xs text-text transition-colors hover:bg-surface-hover"
              >
                Try again
              </button>
            </div>
          )}

          {!isLoading && !error && filteredMemories.length === 0 && (
            <div className="py-12 text-center space-y-2">
              <BrainIcon size={20} className="mx-auto text-text-dim" aria-hidden="true" />
              <p className="text-xs font-medium text-text">No memories found</p>
              <p className="mx-auto max-w-xs text-xs text-text-muted">
                Save key replies using &ldquo;Save to Vault&rdquo; to reuse them in future chats.
              </p>
            </div>
          )}

          {filteredMemories.map((m) => (
            <div
              key={m.id}
              className="p-3 rounded-lg border border-border bg-surface hover:border-border-strong transition-colors space-y-1.5"
              data-testid={`memory-item-${m.id}`}
            >
              <div className="flex items-start justify-between gap-2">
                <span className="text-xs font-semibold text-text line-clamp-1">{m.title}</span>
                <span className="shrink-0 rounded border border-border bg-surface-200 px-1.5 py-0.5 text-xs text-text-secondary">
                  {m.type || 'knowledge'}
                </span>
              </div>
              <p className="text-xs text-text-muted line-clamp-3 leading-relaxed">{m.content}</p>
              {onRecallContext && (
                <div className="pt-1 flex justify-end">
                  <button
                    type="button"
                    onClick={() => {
                      onRecallContext(`[Memory: ${m.title}]\n${m.content}`);
                      onClose();
                    }}
                    className="inline-flex items-center gap-1 text-xs font-medium text-text hover:underline"
                  >
                    <PlusIcon size={12} aria-hidden="true" />
                    <span>Add to chat</span>
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
