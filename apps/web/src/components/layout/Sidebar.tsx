'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import {
  BrainIcon,
  CpuIcon,
  SearchIcon,
  FileTextIcon,
  BriefcaseIcon,
  DatabaseIcon,
  ShieldIcon,
  ClockIcon,
  SettingsIcon,
  BuildingIcon,
  TerminalIcon,
  PlugIcon,
  CalendarIcon,
  ChevronLeftIcon,
  MailIcon,
  HelpCircleIcon,
  CheckIcon,
  CheckSquareIcon,
  EditIcon,
  LockIcon,
  MessageIcon,
  SparklesIcon,
  UserIcon,
  UsersIcon,
  BellIcon,
  XIcon,
  ZapIcon,
  Modal,
} from '@vaeloom/ui-kit';
import {
  getNavigationGroups,
  type DomainAccent,
  type DataMode,
  type AppPortalMode,
} from '@/lib/route-manifest';
import { useAppMode } from '@/hooks/useAppMode';
import { useAuth } from '@/hooks/useAuth';

interface NavLink {
  id: string;
  name: string;
  path: string;
  icon: React.ReactNode;
  dataMode: DataMode;
  domain?: DomainAccent;
}

interface NavGroup {
  label: string;
  links: NavLink[];
  enterprise?: boolean;
}

const DOMAIN_BAR_CLASS: Record<DomainAccent, string> = {
  ops: 'bg-domain-ops',
  chat: 'bg-domain-chat',
  agents: 'bg-domain-agents',
  tools: 'bg-domain-tools',
  memory: 'bg-domain-memory',
  docs: 'bg-domain-docs',
  career: 'bg-domain-career',
  system: 'bg-domain-system',
};

const DOMAIN_ICON_CLASS: Record<DomainAccent, string> = {
  ops: 'text-domain-ops',
  chat: 'text-domain-chat',
  agents: 'text-domain-agents',
  tools: 'text-domain-tools',
  memory: 'text-domain-memory',
  docs: 'text-domain-docs',
  career: 'text-domain-career',
  system: 'text-domain-system',
};

function groupLinks(
  workspaceId: string,
  portalMode?: AppPortalMode | 'all',
  enableEnterprise = false,
): NavGroup[] {
  // E6: enableEnterprise is the server-attested capability from /auth/me —
  // never a client-side NEXT_PUBLIC_* flag.
  const manifestGroups = getNavigationGroups(workspaceId, {
    enableEnterprise,
    portalMode,
  });

  return manifestGroups.map((g) => ({
    label: g.label,
    enterprise: g.enterprise,
    links: g.links.map((link) => ({
      id: link.id,
      name: link.name,
      path: link.path,
      icon: ROUTE_ICONS[link.id] ?? <CpuIcon size={16} />,
      dataMode: link.dataMode,
      domain: link.domain,
    })),
  }));
}

const ROUTE_ICONS: Record<string, React.ReactNode> = {
  dashboard: <CpuIcon size={16} />,
  capabilities: <TerminalIcon size={16} />,
  chat: <MessageIcon size={16} />,
  agents: <UsersIcon size={16} />,
  cognition: <ZapIcon size={16} />,
  council: <UsersIcon size={16} />,
  memory: <BrainIcon size={16} />,
  'vault-sync': <DatabaseIcon size={16} />,
  search: <SearchIcon size={16} />,
  files: <FileTextIcon size={16} />,
  career: <SparklesIcon size={16} />,
  resume: <EditIcon size={16} />,
  jobs: <BriefcaseIcon size={16} />,
  applications: <CheckIcon size={16} />,
  tasks: <CheckSquareIcon size={16} />,
  history: <ClockIcon size={16} />,
  schedule: <CalendarIcon size={16} />,
  approvals: <ShieldIcon size={16} />,
  connectors: <PlugIcon size={16} />,
  email: <MailIcon size={16} />,
  notifications: <BellIcon size={16} />,
  profile: <UserIcon size={16} />,
  settings: <SettingsIcon size={16} />,
  security: <LockIcon size={16} />,
  vault: <LockIcon size={16} />,
  help: <HelpCircleIcon size={16} />,
  billing: <DatabaseIcon size={16} />,
  admin: <BuildingIcon size={16} />,
  organizations: <BuildingIcon size={16} />,
  marketplace: <BuildingIcon size={16} />,
  developer: <TerminalIcon size={16} />,
  'feature-flags': <SettingsIcon size={16} />,
};

interface SidebarNavLinkProps {
  link: NavLink;
  current: boolean;
  collapsed: boolean;
}

function SidebarNavLink({ link, current, collapsed }: SidebarNavLinkProps) {
  const domain = link.domain ?? 'system';
  return (
    <li>
      <Link
        href={link.path}
        title={collapsed ? link.name : undefined}
        aria-label={collapsed ? link.name : undefined}
        aria-current={current ? 'page' : undefined}
        className={`relative flex items-center rounded-md transition-colors text-[13px] leading-[18px] focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-1 focus-visible:ring-offset-surface ${
          collapsed ? 'p-2 justify-center' : 'gap-2.5 px-2.5 py-1'
        } ${
          current
            ? 'bg-surface-hover text-text font-medium'
            : 'text-text-secondary hover:text-text hover:bg-surface-hover/70 font-normal'
        }`}
      >
        {current && (
          <span
            aria-hidden="true"
            className={`absolute left-0 top-1.5 bottom-1.5 w-0.5 rounded-full ${DOMAIN_BAR_CLASS[domain]}`}
          />
        )}
        <span
          className={`shrink-0 ${current ? DOMAIN_ICON_CLASS[domain] : 'text-text-dim'}`}
          aria-hidden="true"
        >
          {link.icon}
        </span>
        {!collapsed ? (
          <>
            <span className="truncate">{link.name}</span>
            {link.dataMode === 'preview' && (
              <span
                aria-hidden="true"
                className="ml-auto text-[11px] font-normal text-text-dim shrink-0"
              >
                Preview
              </span>
            )}
          </>
        ) : (
          <span className="sr-only">{link.name}</span>
        )}
      </Link>
    </li>
  );
}

export interface SidebarProps {
  workspaceId: string;
  isCollapsed?: boolean;
  collapsed?: boolean;
  open?: boolean;
  portalMode?: AppPortalMode | 'all';
  onClose?: () => void;
  onToggleCollapse?: () => void;
  onOpenCommandCenter?: () => void;
}

export function Sidebar({
  workspaceId,
  isCollapsed = false,
  collapsed,
  open = false,
  portalMode,
  onClose,
  onToggleCollapse,
  onOpenCommandCenter,
}: SidebarProps) {
  const pathname = usePathname();
  const { me } = useAuth();
  const enterpriseEnabled = me?.capabilities?.enterprise === true;
  const [showShortcutsModal, setShowShortcutsModal] = useState(false);
  const { mode: contextMode, setMode, cycleMode, currentModeMeta } = useAppMode();
  const effectiveMode = portalMode ?? contextMode;

  const isCol = open ? false : collapsed !== undefined ? collapsed : isCollapsed;
  const groups = groupLinks(workspaceId, effectiveMode, enterpriseEnabled);

  const handleModeChange = (targetMode: AppPortalMode) => {
    setMode(targetMode, true);
  };

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        onToggleCollapse?.();
      }
      if (e.key === '?' && !['INPUT', 'TEXTAREA'].includes((e.target as HTMLElement)?.tagName)) {
        e.preventDefault();
        setShowShortcutsModal(true);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onToggleCollapse]);

  return (
    <>
      <aside
        aria-label="Sidebar navigation"
        className={`h-full border-r border-border-subtle bg-surface flex flex-col transition-[width,transform] duration-200 select-none overflow-hidden ${
          open ? 'fixed inset-y-0 left-0 z-40 w-60 md:relative' : 'hidden md:flex md:relative'
        } ${isCol ? 'md:w-16' : 'md:w-60'}`}
      >
        {/* Brand Header */}
        <div className="flex items-center justify-between h-14 px-3 border-b border-border-subtle shrink-0">
          {!isCol ? (
            <Link
              href={`/workspace/${workspaceId}`}
              className="flex items-center gap-2 min-w-0 rounded-md focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
            >
              <div className="w-6 h-6 rounded-md bg-action flex items-center justify-center text-action-fg font-semibold text-xs shrink-0">
                V
              </div>
              <span className="font-semibold text-sm text-text truncate tracking-tight">
                Vaeloom
              </span>
            </Link>
          ) : (
            <div className="flex items-center justify-center w-full">
              {onToggleCollapse ? (
                <button
                  type="button"
                  aria-label="Expand sidebar"
                  onClick={onToggleCollapse}
                  className="w-8 h-8 rounded-md bg-action flex items-center justify-center text-action-fg font-semibold text-xs hover:bg-action-hover transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
                >
                  V
                </button>
              ) : (
                <div className="w-8 h-8 rounded-md bg-action flex items-center justify-center text-action-fg font-semibold text-xs">
                  V
                </div>
              )}
            </div>
          )}
          {open && onClose && (
            <button
              type="button"
              aria-label="Close navigation"
              onClick={onClose}
              className="md:hidden h-10 w-10 flex items-center justify-center rounded-md text-text-muted hover:text-text hover:bg-surface-hover transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
            >
              <XIcon size={18} />
            </button>
          )}
          {onToggleCollapse && !isCol && (
            <button
              type="button"
              aria-label="Collapse sidebar"
              onClick={onToggleCollapse}
              className="hidden md:flex p-1.5 rounded-md text-text-dim hover:text-text hover:bg-surface-hover transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
            >
              <ChevronLeftIcon size={15} />
            </button>
          )}
        </div>

        {/* Compact Mode Switcher */}
        {!isCol ? (
          <div className="px-2.5 py-2 border-b border-border-subtle shrink-0">
            <div
              role="group"
              aria-label="Application mode"
              className={`grid ${enterpriseEnabled ? 'grid-cols-3' : 'grid-cols-2'} gap-1 p-0.5 rounded-lg bg-surface-100 border border-border-subtle`}
            >
              <button
                type="button"
                aria-pressed={effectiveMode === 'workspace'}
                onClick={() => handleModeChange('workspace')}
                className={`flex items-center justify-center gap-1.5 py-1 px-1.5 rounded-md text-xs font-medium transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent ${
                  effectiveMode === 'workspace'
                    ? 'bg-surface-elevated text-text border border-border'
                    : 'text-text-muted hover:text-text border border-transparent'
                }`}
                title="Personal Workspace"
              >
                <span>User</span>
              </button>
              {enterpriseEnabled && (
                <button
                  type="button"
                  aria-pressed={effectiveMode === 'admin'}
                  onClick={() => handleModeChange('admin')}
                  className={`flex items-center justify-center gap-1.5 py-1 px-1.5 rounded-md text-xs font-medium transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent ${
                    effectiveMode === 'admin'
                      ? 'bg-surface-elevated text-text border border-border'
                      : 'text-text-muted hover:text-text border border-transparent'
                  }`}
                  title="Admin Console"
                >
                  <span>Admin</span>
                </button>
              )}
              <button
                type="button"
                aria-pressed={effectiveMode === 'developer'}
                onClick={() => handleModeChange('developer')}
                className={`flex items-center justify-center gap-1.5 py-1 px-1.5 rounded-md text-xs font-medium transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent ${
                  effectiveMode === 'developer'
                    ? 'bg-surface-elevated text-text border border-border'
                    : 'text-text-muted hover:text-text border border-transparent'
                }`}
                title="Developer Studio"
              >
                <span>Dev</span>
              </button>
            </div>
          </div>
        ) : (
          <div className="flex flex-col items-center py-2 border-b border-border-subtle shrink-0">
            <button
              type="button"
              onClick={() =>
                enterpriseEnabled
                  ? cycleMode()
                  : handleModeChange(effectiveMode === 'workspace' ? 'developer' : 'workspace')
              }
              title={`Active mode: ${currentModeMeta.label} (click to switch)`}
              aria-label={`Active mode: ${currentModeMeta.label}. Click to switch mode.`}
              className="w-8 h-8 rounded-md flex items-center justify-center bg-surface-100 text-text-secondary hover:text-text hover:bg-surface-hover transition-colors border border-border-subtle focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
            >
              {effectiveMode === 'workspace' && <BrainIcon size={14} />}
              {effectiveMode === 'admin' && <BuildingIcon size={14} />}
              {effectiveMode === 'developer' && <TerminalIcon size={14} />}
            </button>
          </div>
        )}

        {/* Navigation Groups */}
        <nav
          className="relative flex-1 min-h-0 overflow-y-auto overscroll-y-contain py-2 px-2 space-y-2.5"
          aria-label="Workspace navigation"
        >
          {groups.map((group, gIdx) => (
            <div key={`group-${group.label || gIdx}`}>
              {!isCol ? (
                <p className="px-2.5 pb-0.5 text-[11px] font-medium text-text-dim flex items-center gap-1.5">
                  <span>{group.label}</span>
                  {group.enterprise && (
                    <span className="text-xs font-normal text-text-dim">gated</span>
                  )}
                </p>
              ) : (
                <div className="mx-2 my-1 border-t border-border-subtle" />
              )}
              <ul className="space-y-0.5">
                {group.links.map((link, lIdx) => (
                  <SidebarNavLink
                    key={`link-${group.label}-${link.id || link.path}-${lIdx}`}
                    link={link}
                    current={pathname === link.path}
                    collapsed={isCol}
                  />
                ))}
              </ul>
            </div>
          ))}
        </nav>

        {/* Footer Utilities */}
        <div
          className={`p-2 border-t border-border-subtle bg-surface shrink-0 ${
            isCol ? 'flex flex-col items-center gap-1.5' : 'space-y-0.5'
          }`}
        >
          {onOpenCommandCenter && (
            <button
              type="button"
              onClick={onOpenCommandCenter}
              title="Command Center (⌘K)"
              className={`flex items-center rounded-md text-xs text-text-secondary hover:text-text hover:bg-surface-hover transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent ${
                isCol ? 'p-2 justify-center' : 'w-full justify-between px-2.5 py-1.5'
              }`}
            >
              <span className="flex items-center gap-2">
                <SearchIcon size={14} className="text-text-dim" />
                {!isCol && <span>Command Center</span>}
              </span>
              {!isCol && (
                <kbd className="font-mono text-xs px-1.5 py-0.5 rounded bg-surface-100 border border-border-subtle text-text-dim">
                  ⌘K
                </kbd>
              )}
            </button>
          )}

          <button
            type="button"
            onClick={() => setShowShortcutsModal(true)}
            title="Keyboard Shortcuts (?)"
            className={`flex items-center rounded-md text-xs text-text-secondary hover:text-text hover:bg-surface-hover transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent ${
              isCol ? 'p-2 justify-center' : 'w-full justify-between px-2.5 py-1.5'
            }`}
          >
            <span className="flex items-center gap-2">
              <HelpCircleIcon size={14} className="text-text-dim" />
              {!isCol && <span>Shortcuts</span>}
            </span>
            {!isCol && (
              <kbd className="font-mono text-xs px-1.5 py-0.5 rounded bg-surface-100 border border-border-subtle text-text-dim">
                ?
              </kbd>
            )}
          </button>
        </div>
      </aside>

      <Modal
        isOpen={showShortcutsModal}
        onClose={() => setShowShortcutsModal(false)}
        title="Keyboard shortcuts"
        size="sm"
      >
        <div className="space-y-2 text-sm">
          <div className="flex items-center justify-between py-2 border-b border-border-subtle">
            <span className="text-text-secondary">Open Command Center</span>
            <kbd className="font-mono text-xs px-2 py-0.5 rounded bg-surface-100 border border-border text-text-secondary">
              ⌘K / Ctrl+K
            </kbd>
          </div>
          <div className="flex items-center justify-between py-2 border-b border-border-subtle">
            <span className="text-text-secondary">Toggle sidebar</span>
            <kbd className="font-mono text-xs px-2 py-0.5 rounded bg-surface-100 border border-border text-text-secondary">
              ⌘B / Ctrl+B
            </kbd>
          </div>
          <div className="flex items-center justify-between py-2">
            <span className="text-text-secondary">Show shortcuts</span>
            <kbd className="font-mono text-xs px-2 py-0.5 rounded bg-surface-100 border border-border text-text-secondary">
              ?
            </kbd>
          </div>
        </div>
      </Modal>
    </>
  );
}
