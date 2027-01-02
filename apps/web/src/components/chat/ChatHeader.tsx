import type { JSX } from 'react';
import { ChevronRightIcon, UsersIcon } from '@vaeloom/ui-kit';
import type { ModelOption } from './types';
import { ChatModelSelector } from './ChatModelSelector';
import { ChatSessionInspectorPopover } from './ChatSessionInspectorPopover';

export interface ChatHeaderProps {
  workspaceId: string;
  agentName: string;
  agentCount: number | null;
  durableMode: boolean;
  onDurableModeChange: (v: boolean) => void;
  connectionStatus: string | undefined;
  drawerOpen: boolean;
  onToggleDrawer: () => void;
  railCollapsed?: boolean;
  onExpandRail?: () => void;
  onNewChat: () => void;
  selectedModel?: string;
  onSelectModel?: (modelId: string) => void;
  availableModels?: ModelOption[];
  temperature?: number;
  onTemperatureChange?: (temp: number) => void;
  selectedSquad?: string[];
  onToggleMemoryDrawer?: () => void;
  contextTotalTokens?: number;
  contextMaxTokens?: number;
  onCompact?: () => void;
  isCompacting?: boolean;
}

/**
 * The `h1` is deliberately NOT the `text-3xl font-display` PageHeader scale. Chat
 * is a documented full-bleed exemption (`Page.tsx` "FULL-BLEED EXEMPTIONS"), and
 * the live e2e suite asserts `heading level 1, name "Chat"`.
 */
export function ChatHeader({
  workspaceId,
  agentName,
  agentCount,
  durableMode,
  onDurableModeChange,
  connectionStatus,
  drawerOpen,
  onToggleDrawer,
  railCollapsed = false,
  onExpandRail,
  onNewChat,
  selectedModel,
  onSelectModel,
  availableModels,
  temperature = 0.7,
  onTemperatureChange,
  selectedSquad = [],
  onToggleMemoryDrawer,
  contextTotalTokens,
  contextMaxTokens,
  onCompact,
  isCompacting,
}: ChatHeaderProps): JSX.Element {
  const statusDot =
    connectionStatus === 'connected'
      ? 'bg-success'
      : connectionStatus === 'connecting'
        ? 'bg-warning animate-pulse motion-reduce:animate-none'
        : 'bg-text-dim';

  const isAuto = agentName === 'auto';

  return (
    <div className="relative z-30 flex h-12 shrink-0 items-center justify-between gap-1.5 sm:gap-3 border-b border-border/60 px-2.5 sm:px-5 bg-surface">
      {/* Identity & Navigation Zone */}
      <div className="flex min-w-0 flex-1 items-center gap-1.5 sm:gap-2 overflow-hidden">
        <button
          type="button"
          onClick={onToggleDrawer}
          aria-label="Toggle conversation list"
          aria-expanded={drawerOpen}
          aria-controls="chat-thread-rail"
          data-chat-drawer-trigger=""
          className="-ml-1 rounded-lg p-1.5 text-text transition-colors hover:bg-surface-hover motion-reduce:transition-none md:hidden shrink-0"
        >
          <svg
            aria-hidden="true"
            focusable="false"
            className="w-4 h-4"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
          >
            <path strokeWidth={1.5} d="M3.75 6.75h16.5M3.75 12h16.5M3.75 17.25h16.5" />
          </svg>
        </button>

        {railCollapsed && onExpandRail && (
          <button
            type="button"
            onClick={onExpandRail}
            aria-label="Expand conversations"
            title="Show conversations"
            className="hidden md:inline-flex items-center justify-center rounded-md p-1 text-text-muted hover:bg-surface-hover hover:text-text transition-colors shrink-0"
          >
            <ChevronRightIcon size={15} />
          </button>
        )}

        <h1 className="text-sm font-semibold text-text shrink-0">Chat</h1>

        <span className="hidden font-mono text-xs text-text-dim whitespace-nowrap shrink-0 2xl:inline">
          · {workspaceId.slice(0, 8)}
        </span>

        {/* Resilient Agent Badge: hidden on narrow 375px so controls never overflow */}
        <span
          className={`hidden sm:inline-flex min-w-[4.25rem] max-w-[10rem] items-center gap-1.5 truncate rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors shrink-0 ${
            isAuto
              ? 'border-border bg-surface-100 text-text-secondary'
              : 'border-action/60 bg-action/15 text-text'
          }`}
          title={`Active Agent: ${isAuto ? 'Auto' : agentName}`}
        >
          <span
            aria-hidden="true"
            className={`h-1.5 w-1.5 shrink-0 rounded-full ${isAuto ? 'bg-text-dim' : 'bg-action'}`}
          />
          <span className="truncate">{isAuto ? 'Auto' : agentName}</span>
        </span>

        {selectedSquad.length > 1 && (
          <span className="hidden md:inline-flex items-center gap-1 rounded-full border border-border bg-surface-200 px-2 py-0.5 text-xs text-text shrink-0">
            <UsersIcon size={12} aria-hidden="true" />
            <span>Squad: {selectedSquad.length}</span>
          </span>
        )}

        {connectionStatus !== undefined && (
          <span
            className="hidden lg:inline-flex shrink-0 items-center gap-1.5 rounded-full border border-border bg-surface-100 px-2 py-0.5 text-xs whitespace-nowrap"
            title={`Realtime: ${connectionStatus}`}
          >
            <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${statusDot}`} />
            <span className="sr-only 2xl:not-sr-only text-text-secondary">{connectionStatus}</span>
          </span>
        )}
      </div>

      {/* Action Zone: Model Selector, Session Inspector Popover, New Chat */}
      <div className="flex min-w-0 shrink-0 items-center gap-1.5 sm:gap-2">
        {selectedModel && onSelectModel && availableModels && (
          <ChatModelSelector
            selectedModel={selectedModel}
            onSelectModel={onSelectModel}
            availableModels={availableModels}
            temperature={temperature}
            onTemperatureChange={onTemperatureChange ?? (() => {})}
          />
        )}

        <span className="hidden text-xs text-text-muted 2xl:inline whitespace-nowrap shrink-0">
          {agentCount === null ? 'Loading agents…' : `${agentCount} agents`}
        </span>

        <ChatSessionInspectorPopover
          totalTokens={contextTotalTokens}
          maxTokens={contextMaxTokens}
          modelId={selectedModel ?? 'default'}
          durableMode={durableMode}
          onDurableModeChange={onDurableModeChange}
          onCompact={onCompact}
          isCompacting={isCompacting}
          onToggleMemoryDrawer={onToggleMemoryDrawer}
          agentCount={agentCount}
        />

        <button
          type="button"
          onClick={onNewChat}
          className="rounded-lg border border-border-strong bg-surface-100 px-2 sm:px-3 py-1.5 text-xs font-medium text-text whitespace-nowrap shrink-0 transition-colors hover:bg-surface-hover active:bg-surface-200 motion-reduce:transition-none"
        >
          <span className="sm:hidden">New</span>
          <span className="hidden sm:inline">New chat</span>
        </button>
      </div>
    </div>
  );
}
