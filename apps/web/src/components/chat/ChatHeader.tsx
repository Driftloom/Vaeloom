import type { JSX } from 'react';
import { ChevronRightIcon } from '@vaeloom/ui-kit';
import type { ModelOption } from './types';
import { ChatModelSelector } from './ChatModelSelector';
import { ChatSessionInspectorPopover } from './ChatSessionInspectorPopover';
import { ChatSquadPopover } from './ChatSquadPopover';

export interface ChatHeaderProps {
  workspaceId: string;
  agentName: string;
  agentCount: number | null;
  durableMode: boolean;
  onDurableModeChange: (v: boolean) => void;
  durableUnavailable?: boolean;
  connectionStatus: string | undefined;
  drawerOpen: boolean;
  onToggleDrawer: () => void;
  railCollapsed?: boolean;
  onExpandRail?: () => void;
  onNewChat: () => void;
  selectedModel?: string;
  onSelectModel?: (modelId: string) => void;
  availableModels?: ModelOption[];
  defaultModelsOpen?: boolean;
  temperature?: number;
  onTemperatureChange?: (temp: number) => void;
  selectedSquad?: string[];
  onToggleSquadAgent?: (agentId: string) => void;
  onSelectSquad?: (squad: string[]) => void;
  defaultSquadOpen?: boolean;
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
  durableUnavailable = false,
  connectionStatus,
  drawerOpen,
  onToggleDrawer,
  railCollapsed = false,
  onExpandRail,
  onNewChat,
  selectedModel,
  onSelectModel,
  availableModels,
  defaultModelsOpen = false,
  temperature = 0.7,
  onTemperatureChange,
  selectedSquad = [],
  onToggleSquadAgent,
  onSelectSquad,
  defaultSquadOpen = false,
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
    <div className="relative z-30 flex h-12 shrink-0 items-center justify-between gap-1 sm:gap-3 border-b border-border-subtle px-2.5 sm:px-5 bg-surface">
      {/* Identity & Navigation Zone */}
      <div className="flex min-w-0 flex-1 items-center gap-1 sm:gap-2">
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

        {!isAuto && (
          <span
            className="hidden sm:inline-flex min-w-0 max-w-[10rem] items-center gap-1.5 truncate rounded-full border border-border-strong bg-surface-100 px-2.5 py-0.5 text-xs font-medium text-text shrink-0"
            title={`Active Agent: ${agentName}`}
          >
            <span aria-hidden="true" className="h-1.5 w-1.5 shrink-0 rounded-full bg-domain-chat" />
            <span className="truncate">{agentName}</span>
          </span>
        )}

        {connectionStatus !== undefined && (
          <span
            className="hidden lg:inline-flex shrink-0 items-center gap-1.5 px-1.5 py-0.5 text-xs whitespace-nowrap"
            title={`Realtime: ${connectionStatus}`}
          >
            <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${statusDot}`} />
            <span className="sr-only 2xl:not-sr-only text-text-dim">{connectionStatus}</span>
          </span>
        )}
      </div>

      {/* Action Zone: Squad, Model, Session Controls, New Chat */}
      <div className="flex min-w-0 shrink-0 items-center gap-1 sm:gap-2">
        {onToggleSquadAgent && onSelectSquad && (
          <ChatSquadPopover
            selectedSquad={selectedSquad}
            onToggleAgent={onToggleSquadAgent}
            onSelectSquad={onSelectSquad}
            defaultOpen={defaultSquadOpen}
          />
        )}

        {selectedModel && onSelectModel && availableModels && (
          <ChatModelSelector
            selectedModel={selectedModel}
            onSelectModel={onSelectModel}
            availableModels={availableModels}
            temperature={temperature}
            onTemperatureChange={onTemperatureChange ?? (() => {})}
            defaultOpen={defaultModelsOpen}
          />
        )}

        <ChatSessionInspectorPopover
          totalTokens={contextTotalTokens}
          maxTokens={contextMaxTokens}
          modelId={selectedModel ?? 'default'}
          durableMode={durableMode}
          onDurableModeChange={onDurableModeChange}
          durableUnavailable={durableUnavailable}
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
