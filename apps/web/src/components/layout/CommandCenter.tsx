'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useRouter, usePathname } from 'next/navigation';
import { useAuth } from '../../hooks/useAuth';
import { useTheme } from '../../hooks/useTheme';
import { searchApi } from '@/lib/api-client';
import { hasDynamicSegments, WORKSPACE_ROUTES } from '@/lib/route-manifest';
import {
  BrainIcon,
  CpuIcon,
  Modal,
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
  CheckIcon,
  CheckSquareIcon,
  EditIcon,
  LockIcon,
  MessageIcon,
  SparklesIcon,
  UserIcon,
  UsersIcon,
  MailIcon,
  HelpCircleIcon,
  PlusIcon,
  UploadIcon,
  SunIcon,
  MoonIcon,
  MenuIcon,
  DownloadIcon,
  LogOutIcon,
  BellIcon,
  ZapIcon,
  Spinner,
} from '@vaeloom/ui-kit';

export type CommandCategory = 'all' | 'navigation' | 'actions' | 'search';

export interface CommandItem {
  id: string;
  title: string;
  subtitle?: string;
  category: 'navigation' | 'actions' | 'search';
  badge?: string;
  shortcut?: string;
  icon: React.ReactNode;
  perform: () => void;
}

interface SearchResultItem {
  id: string;
  text: string;
  source: string;
  score: number;
  metadata?: Record<string, unknown>;
}

const RECENT_KEY = 'vaeloom.commandCenter.recent';

const ROUTE_ICONS: Record<string, React.ReactNode> = {
  dashboard: <CpuIcon size={16} />,
  capabilities: <TerminalIcon size={16} />,
  chat: <MessageIcon size={16} />,
  agents: <UsersIcon size={16} />,
  cognition: <ZapIcon size={16} />,
  council: <UsersIcon size={16} />,
  memory: <BrainIcon size={16} />,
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

const ROUTE_SHORTCUTS: Record<string, string> = {
  dashboard: 'G D',
  capabilities: 'G C',
  chat: 'G A',
  memory: 'G M',
  settings: 'G S',
};

const SOURCE_LABELS: Record<string, string> = {
  vault_note: 'Vault note',
  memory: 'Memory',
  document: 'Document',
  agent: 'Agent',
  resume: 'Resume',
  job: 'Job',
  task: 'Task',
};

const THEME_LABELS = {
  dark: 'Dark',
  light: 'Light',
  'high-contrast': 'High Contrast',
} as const;

export function CommandCenter({
  open,
  onClose,
  onToggleSidebar,
}: {
  open: boolean;
  onClose: () => void;
  onToggleSidebar?: () => void;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const { logout, me } = useAuth();
  const { toggleTheme, theme } = useTheme();
  const [query, setQuery] = useState('');
  const [activeCategory, setActiveCategory] = useState<CommandCategory>('all');
  const [focusedIndex, setFocusedIndex] = useState(0);
  const [searchResults, setSearchResults] = useState<SearchResultItem[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [recentIds, setRecentIds] = useState<string[]>([]);
  const inputRef = useRef<HTMLInputElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const workspaceId = useMemo(() => {
    const match = pathname?.match(/\/workspace\/([^/]+)/);
    return match ? match[1] : null;
  }, [pathname]);

  const ws = useCallback(
    (subpath: string) => (workspaceId ? `/workspace/${workspaceId}${subpath}` : '/workspace'),
    [workspaceId],
  );

  useEffect(() => {
    try {
      const stored = localStorage.getItem(RECENT_KEY);
      if (stored) {
        const parsed: unknown = JSON.parse(stored);
        if (Array.isArray(parsed)) setRecentIds(parsed.filter((v) => typeof v === 'string'));
      }
    } catch {
      // ignore
    }
  }, []);

  const saveRecent = useCallback((id: string) => {
    try {
      setRecentIds((prev) => {
        const next = [id, ...prev.filter((item) => item !== id)].slice(0, 6);
        localStorage.setItem(RECENT_KEY, JSON.stringify(next));
        return next;
      });
    } catch {
      // ignore
    }
  }, []);

  const isEnterprise = me?.capabilities?.enterprise === true;

  const navigationCommands = useMemo<CommandItem[]>(() => {
    return WORKSPACE_ROUTES.filter(
      (r) => (!r.enterprise || isEnterprise) && !hasDynamicSegments(r.subpath),
    ).map((r) => {
      const path = r.subpath ? `/${r.subpath}` : '';
      return {
        id: `nav-${r.id}`,
        title: r.label,
        subtitle: r.description,
        category: 'navigation',
        badge: r.dataMode === 'preview' ? `${r.section} (Preview)` : r.section,
        shortcut: ROUTE_SHORTCUTS[r.id],
        icon: ROUTE_ICONS[r.id] ?? <CpuIcon size={16} />,
        perform: () => {
          router.push(ws(path));
          onClose();
        },
      };
    });
  }, [ws, router, onClose, isEnterprise]);

  const nextThemeLabel =
    theme === 'dark'
      ? THEME_LABELS.light
      : theme === 'light'
        ? THEME_LABELS['high-contrast']
        : THEME_LABELS.dark;

  const actionCommands = useMemo<CommandItem[]>(() => {
    return [
      {
        id: 'act-new-agent',
        title: 'Create agent',
        subtitle: 'Open Capabilities to configure a new agent',
        category: 'actions',
        shortcut: 'N',
        badge: 'Action',
        icon: <PlusIcon size={16} className="text-domain-agents" />,
        perform: () => {
          router.push(ws('/capabilities?category=agents&action=new'));
          onClose();
        },
      },
      {
        id: 'act-new-chat',
        title: 'New chat',
        subtitle: 'Start a fresh conversation',
        category: 'actions',
        badge: 'Action',
        icon: <PlusIcon size={16} className="text-domain-chat" />,
        perform: () => {
          router.push(ws('/chat?new=true'));
          onClose();
        },
      },
      {
        id: 'act-upload-resume',
        title: 'Upload document or resume',
        subtitle: 'Add files to your workspace',
        category: 'actions',
        badge: 'Action',
        icon: <UploadIcon size={16} className="text-domain-docs" />,
        perform: () => {
          router.push(ws('/documents'));
          onClose();
        },
      },
      {
        id: 'act-toggle-theme',
        title: `Switch theme to ${nextThemeLabel}`,
        subtitle: `Current: ${THEME_LABELS[theme]}`,
        category: 'actions',
        shortcut: 'T',
        badge: 'Theme',
        icon:
          theme === 'light' ? (
            <MoonIcon size={16} className="text-domain-system" />
          ) : (
            <SunIcon size={16} className="text-domain-ops" />
          ),
        perform: () => {
          toggleTheme();
          onClose();
        },
      },
      {
        id: 'act-toggle-sidebar',
        title: 'Toggle sidebar',
        subtitle: 'Expand or collapse workspace navigation',
        category: 'actions',
        shortcut: 'Ctrl+B',
        badge: 'Layout',
        icon: <MenuIcon size={16} className="text-domain-system" />,
        perform: () => {
          onToggleSidebar?.();
          onClose();
        },
      },
      {
        id: 'act-security-sessions',
        title: 'Manage active sessions',
        subtitle: 'Review devices and revoke access',
        category: 'actions',
        badge: 'Security',
        icon: <ShieldIcon size={16} className="text-domain-system" />,
        perform: () => {
          router.push(ws('/settings/security'));
          onClose();
        },
      },
      {
        id: 'act-export-data',
        title: 'Export personal data',
        subtitle: 'Download your data from settings',
        category: 'actions',
        badge: 'Privacy',
        icon: <DownloadIcon size={16} className="text-domain-system" />,
        perform: () => {
          router.push(ws('/settings'));
          onClose();
        },
      },
      {
        id: 'act-logout',
        title: 'Log out',
        subtitle: 'Sign out of this device',
        category: 'actions',
        badge: 'Auth',
        icon: <LogOutIcon size={16} className="text-error" />,
        perform: () => {
          logout();
          router.replace('/login');
          onClose();
        },
      },
    ];
  }, [router, ws, onClose, theme, nextThemeLabel, toggleTheme, onToggleSidebar, logout]);

  useEffect(() => {
    if (!open || !query.trim() || query.length < 2) {
      setSearchResults([]);
      setIsSearching(false);
      return;
    }

    const timer = setTimeout(async () => {
      setIsSearching(true);
      try {
        const res = await searchApi.all({ query: query.trim(), limit: 6 });
        setSearchResults(res.results ?? []);
      } catch {
        setSearchResults([]);
      } finally {
        setIsSearching(false);
      }
    }, 250);

    return () => clearTimeout(timer);
  }, [query, open]);

  const searchCommands = useMemo<CommandItem[]>(() => {
    return searchResults.map((r) => {
      const matchScore = Math.round(r.score * 100);
      const isVault =
        r.source === 'vault_note' ||
        r.metadata?.['category'] === 'vault_note' ||
        r.metadata?.['source_type'] === 'vault_note';

      const sourceLabel = isVault ? 'Vault note' : (SOURCE_LABELS[r.source] ?? r.source);
      const badgeLabel = isVault ? 'Vault' : `${matchScore}%`;

      return {
        id: `search-${r.source}-${r.id}`,
        title: r.text,
        subtitle: `${sourceLabel} · ${matchScore}% match`,
        category: 'search',
        badge: badgeLabel,
        icon: isVault ? (
          <DatabaseIcon size={16} className="text-domain-memory" />
        ) : (
          <SearchIcon size={16} className="text-domain-system" />
        ),
        perform: () => {
          if (r.source === 'document') {
            router.push(ws(`/documents/${r.id}`));
          } else if (isVault || r.source === 'memory') {
            router.push(ws(`/memory?query=${encodeURIComponent(r.text)}`));
          } else if (r.source === 'agent') {
            router.push(ws('/capabilities?category=agents'));
          } else {
            router.push(ws('/schedule'));
          }
          onClose();
        },
      };
    });
  }, [searchResults, router, ws, onClose]);

  const filteredCommands = useMemo(() => {
    let pool: CommandItem[] = [];
    if (activeCategory === 'navigation') pool = navigationCommands;
    else if (activeCategory === 'actions') pool = actionCommands;
    else if (activeCategory === 'search') pool = searchCommands;
    else pool = [...actionCommands, ...navigationCommands, ...searchCommands];

    if (!query.trim()) {
      if (activeCategory === 'all' && recentIds.length > 0) {
        const recentSet = new Set(recentIds);
        const recent = recentIds
          .map((id) => pool.find((cmd) => cmd.id === id))
          .filter((c): c is CommandItem => Boolean(c));
        const rest = pool.filter((cmd) => !recentSet.has(cmd.id));
        return [...recent, ...rest];
      }
      return pool;
    }

    const q = query.toLowerCase().trim();
    const matches = pool.filter(
      (cmd) =>
        cmd.title.toLowerCase().includes(q) ||
        (cmd.subtitle && cmd.subtitle.toLowerCase().includes(q)) ||
        (cmd.badge && cmd.badge.toLowerCase().includes(q)),
    );
    return matches.sort((a, b) => {
      const rank = (cmd: CommandItem) => {
        const title = cmd.title.toLowerCase();
        if (title === q) return 0;
        if (title.startsWith(q)) return 1;
        if (title.includes(q)) return 2;
        return 3;
      };
      return rank(a) - rank(b);
    });
  }, [activeCategory, navigationCommands, actionCommands, searchCommands, query, recentIds]);

  useEffect(() => {
    setFocusedIndex(0);
  }, [query, activeCategory]);

  useEffect(() => {
    const el = itemRefs.current[focusedIndex];
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ block: 'nearest' });
    }
  }, [focusedIndex]);

  useEffect(() => {
    if (open) {
      setFocusedIndex(0);
      setQuery('');
      setActiveCategory('all');
      setTimeout(() => inputRef.current?.focus(), 30);
    }
  }, [open]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setFocusedIndex((prev) => (prev + 1) % Math.max(1, filteredCommands.length));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setFocusedIndex((prev) =>
        prev - 1 < 0 ? Math.max(0, filteredCommands.length - 1) : prev - 1,
      );
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const selected = filteredCommands[focusedIndex];
      if (selected) {
        saveRecent(selected.id);
        selected.perform();
      }
    } else if (e.key === 'Tab') {
      e.preventDefault();
      const cats: CommandCategory[] = ['all', 'navigation', 'actions', 'search'];
      const curr = cats.indexOf(activeCategory);
      const nextIdx = e.shiftKey
        ? (curr - 1 + cats.length) % cats.length
        : (curr + 1) % cats.length;
      setActiveCategory(cats[nextIdx]!);
    }
  };

  return (
    <Modal isOpen={open} onClose={onClose} title="Command Center" size="xl">
      <div className="-mx-6 -my-4 flex flex-col max-h-[70dvh]" onKeyDown={handleKeyDown}>
        {/* Search bar */}
        <div className="flex items-center gap-3 px-4 py-3 border-b border-border bg-surface-elevated">
          <SearchIcon size={18} className="text-text-dim shrink-0" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to a page, run an action, or search…"
            className="flex-1 bg-transparent text-sm text-text placeholder:text-text-muted outline-hidden"
            autoComplete="off"
            spellCheck="false"
            aria-label="Command search"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              className="text-xs text-text-muted hover:text-text px-2 py-0.5 rounded bg-surface-hover transition-colors"
            >
              Clear
            </button>
          )}
          <kbd className="hidden sm:inline-flex items-center font-mono text-xs text-text-dim border border-border rounded px-1.5 py-0.5 bg-surface">
            Esc
          </kbd>
        </div>

        {/* Category filter tabs */}
        <div className="flex items-center gap-1 px-4 py-2 border-b border-border-subtle bg-surface overflow-x-auto overscroll-x-contain scrollbar-none text-xs">
          {(
            [
              { id: 'all', label: 'All' },
              { id: 'navigation', label: 'Pages' },
              { id: 'actions', label: 'Actions' },
              { id: 'search', label: 'Results' },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              aria-pressed={activeCategory === tab.id}
              onClick={() => setActiveCategory(tab.id)}
              className={`px-2.5 py-1 rounded-md font-medium transition-colors ${
                activeCategory === tab.id
                  ? 'bg-surface-hover text-text border border-border'
                  : 'text-text-muted hover:text-text border border-transparent'
              }`}
            >
              {tab.label}
            </button>
          ))}
          {isSearching && (
            <span className="ml-auto text-xs text-text-muted flex items-center gap-1.5">
              <Spinner size="sm" />
              Searching…
            </span>
          )}
        </div>

        {/* Results List */}
        <div className="flex-1 min-h-0 overflow-y-auto overscroll-contain p-2 space-y-0.5">
          {filteredCommands.length === 0 ? (
            <div className="p-8 text-center">
              <p className="text-sm font-medium text-text">No matches</p>
              <p className="text-xs text-text-muted mt-1">
                Try searching for &ldquo;memory&rdquo;, &ldquo;resume&rdquo;, or
                &ldquo;settings&rdquo;.
              </p>
            </div>
          ) : (
            filteredCommands.map((item, index) => {
              const isFocused = index === focusedIndex;
              return (
                <button
                  key={item.id}
                  ref={(el) => {
                    itemRefs.current[index] = el;
                  }}
                  type="button"
                  onClick={() => {
                    saveRecent(item.id);
                    item.perform();
                  }}
                  onMouseEnter={() => setFocusedIndex(index)}
                  className={`w-full text-left rounded-lg px-3 py-2 transition-colors flex items-center justify-between gap-3 focus:outline-hidden ${
                    isFocused
                      ? 'bg-surface-hover text-text border border-border'
                      : 'border border-transparent hover:bg-surface-hover/60'
                  }`}
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <div
                      className={`w-7 h-7 rounded-md flex items-center justify-center shrink-0 ${
                        isFocused ? 'bg-surface-200 text-text' : 'bg-surface-100 text-text-muted'
                      }`}
                    >
                      {item.icon}
                    </div>
                    <div className="min-w-0">
                      <p className="text-sm font-medium truncate text-text">{item.title}</p>
                      {item.subtitle && (
                        <p className="text-xs text-text-muted truncate">{item.subtitle}</p>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {item.badge && (
                      <span className="text-xs px-2 py-0.5 rounded bg-surface-100 text-text-muted">
                        {item.badge}
                      </span>
                    )}
                    {item.shortcut && (
                      <kbd className="font-mono text-xs px-1.5 py-0.5 rounded border border-border-subtle bg-surface text-text-muted">
                        {item.shortcut}
                      </kbd>
                    )}
                  </div>
                </button>
              );
            })
          )}
        </div>

        {/* Footer legend */}
        <div className="px-4 py-2 border-t border-border-subtle bg-surface flex items-center gap-4 text-xs text-text-dim">
          <span>
            <kbd className="font-mono px-1 py-0.5 border border-border-subtle rounded bg-surface-100 text-text-muted">
              ↑↓
            </kbd>{' '}
            move
          </span>
          <span>
            <kbd className="font-mono px-1 py-0.5 border border-border-subtle rounded bg-surface-100 text-text-muted">
              ↵
            </kbd>{' '}
            open
          </span>
          <span>
            <kbd className="font-mono px-1 py-0.5 border border-border-subtle rounded bg-surface-100 text-text-muted">
              tab
            </kbd>{' '}
            filter
          </span>
        </div>
      </div>
    </Modal>
  );
}
