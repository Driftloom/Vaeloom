import type { JSX } from 'react';
import { ChevronRightIcon, MenuIcon, PlusIcon } from '@vaeloom/ui-kit';

export interface ChatHeaderProps {
  workspaceId: string;
  activeThreadTitle?: string;
  connectionStatus: string | undefined;
  drawerOpen: boolean;
  onToggleDrawer: () => void;
  railCollapsed?: boolean;
  onExpandRail?: () => void;
  onNewChat: () => void;
}

/**
 * Calm room-identity header bar.
 *
 * All per-turn controls (Agent/Auto, Squad, Model, Style, Context/Session) live
 * inside the unified composer dock so the top bar stays uncluttered at every
 * breakpoint from 375px to 1440px+.
 *
 * Keeps `<h1>Chat</h1>` as required by the live e2e suite and full-bleed
 * exemption contract.
 */
export function ChatHeader({
  activeThreadTitle,
  connectionStatus,
  drawerOpen,
  onToggleDrawer,
  railCollapsed = false,
  onExpandRail,
  onNewChat,
}: ChatHeaderProps): JSX.Element {
  const showConnectionWarning = connectionStatus !== undefined && connectionStatus !== 'connected';

  return (
    <div className="relative z-30 flex h-12 shrink-0 items-center justify-between gap-2 border-b border-border-subtle bg-surface px-3 sm:px-5">
      <div className="flex min-w-0 flex-1 items-center gap-2">
        <button
          type="button"
          onClick={onToggleDrawer}
          aria-label="Toggle conversation list"
          aria-expanded={drawerOpen}
          aria-controls="chat-thread-rail"
          data-chat-drawer-trigger=""
          className="-ml-1 inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-lg text-text transition-colors hover:bg-surface-hover motion-reduce:transition-none sm:h-8 sm:w-8 lg:hidden"
        >
          <MenuIcon size={16} aria-hidden="true" />
        </button>

        {railCollapsed && onExpandRail && (
          <button
            type="button"
            onClick={onExpandRail}
            aria-label="Expand conversations"
            title="Show conversations"
            className="hidden h-8 w-8 shrink-0 items-center justify-center rounded-lg text-text-muted transition-colors hover:bg-surface-hover hover:text-text motion-reduce:transition-none lg:inline-flex"
          >
            <ChevronRightIcon size={16} aria-hidden="true" />
          </button>
        )}

        <h1 className="shrink-0 text-sm font-semibold text-text">Chat</h1>

        {activeThreadTitle && (
          <span
            className="hidden min-w-0 truncate border-l border-border-subtle pl-2 text-xs text-text-muted sm:inline"
            title={activeThreadTitle}
          >
            {activeThreadTitle}
          </span>
        )}

        {showConnectionWarning && (
          <span
            role="status"
            className="hidden shrink-0 items-center gap-1.5 rounded-full border border-warning/30 bg-warning/10 px-2 py-0.5 text-xs text-warning-fg sm:inline-flex"
            title={`Realtime: ${connectionStatus}`}
          >
            <span
              aria-hidden="true"
              className="h-1.5 w-1.5 rounded-full bg-warning animate-pulse motion-reduce:animate-none"
            />
            <span>{connectionStatus === 'connecting' ? 'Reconnecting…' : 'Offline'}</span>
          </span>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <button
          type="button"
          onClick={onNewChat}
          className="inline-flex h-10 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border border-border-strong bg-surface-100 px-2.5 text-xs font-medium text-text transition-colors hover:bg-surface-hover active:bg-surface-200 motion-reduce:transition-none sm:h-8"
        >
          <PlusIcon size={14} aria-hidden="true" />
          <span className="sm:hidden">New</span>
          <span className="hidden sm:inline">New chat</span>
        </button>
      </div>
    </div>
  );
}
