'use client';

import React, { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter, usePathname } from 'next/navigation';
import { useAuth } from '../../hooks/useAuth';
import { notificationApi } from '@/lib/api-client';
import type { NotificationResponse } from '@/lib/api-client';
import { ThemeToggle } from './ThemeToggle';
import {
  MenuIcon,
  SearchIcon,
  BellIcon,
  UserIcon,
  SettingsIcon,
  LogOutIcon,
  ChevronDownIcon,
  Breadcrumb,
} from '@vaeloom/ui-kit';

import { resolveBreadcrumb } from '@/lib/route-manifest';

export function TopNav({
  onMenuClick,
  sidebarCollapsed,
  onOpenCommandCenter,
}: {
  onMenuClick?: () => void;
  sidebarCollapsed?: boolean;
  onOpenCommandCenter?: () => void;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const { user, me, logout } = useAuth();
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [notifications, setNotifications] = useState<NotificationResponse[]>([]);
  const [loadingNotifs, setLoadingNotifs] = useState(false);

  const workspaceId = useMemo(() => {
    const m = pathname?.match(/\/workspace\/([^/]+)/);
    return m ? m[1] : null;
  }, [pathname]);

  const currentWorkspace = useMemo(() => {
    if (!me?.workspaces || !workspaceId) return null;
    return me.workspaces.find((w) => w.id === workspaceId) || null;
  }, [me?.workspaces, workspaceId]);

  const breadcrumb = useMemo(() => resolveBreadcrumb(pathname || ''), [pathname]);

  useEffect(() => {
    if (!workspaceId) return;
    let isMounted = true;
    const fetchNotifs = async () => {
      setLoadingNotifs(true);
      try {
        const list = await notificationApi.list();
        if (isMounted) {
          setNotifications(list ?? []);
        }
      } catch {
        // non-fatal
      } finally {
        if (isMounted) setLoadingNotifs(false);
      }
    };
    void fetchNotifs();
    return () => {
      isMounted = false;
    };
  }, [workspaceId]);

  useEffect(() => {
    setDropdownOpen(false);
    setNotifOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!dropdownOpen && !notifOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setDropdownOpen(false);
        setNotifOpen(false);
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [dropdownOpen, notifOpen]);

  const userInitials = user?.displayName
    ? user.displayName
        .split(' ')
        .map((p) => p[0])
        .slice(0, 2)
        .join('')
        .toUpperCase()
    : (user?.email?.[0]?.toUpperCase() ?? 'U');

  const handleLogout = () => {
    logout();
    router.replace('/login');
  };

  const unreadCount = notifications.filter(
    (n) => n.status !== 'READ' && n.status !== 'DELIVERED',
  ).length;

  return (
    <header className="h-14 border-b border-border-subtle bg-surface flex items-center justify-between px-3 sm:px-5 shrink-0 z-20">
      {/* Left section: Sidebar toggle & Dynamic Breadcrumb */}
      <div className="flex items-center gap-2 sm:gap-3 min-w-0 shrink">
        <button
          type="button"
          onClick={onMenuClick}
          aria-label="Toggle navigation"
          title={sidebarCollapsed ? 'Expand sidebar (Ctrl+B)' : 'Collapse sidebar (Ctrl+B)'}
          className="min-h-[40px] min-w-[40px] flex items-center justify-center -ml-1 rounded-md text-text-muted hover:text-text hover:bg-surface-200 transition-colors focus:outline-hidden focus-visible:ring-1 focus-visible:ring-accent shrink-0"
        >
          <MenuIcon size={18} />
        </button>

        {/* Dynamic Breadcrumb Hierarchy */}
        <Breadcrumb
          className="hidden sm:flex"
          linkComponent={Link}
          items={[
            {
              label: currentWorkspace?.name || 'Workspace',
              href: workspaceId ? `/workspace/${workspaceId}` : '/workspace',
              className: 'max-w-[80px] sm:max-w-[110px] xl:max-w-[150px]',
            },
            {
              label: breadcrumb.section,
              itemClassName: 'hidden xl:flex',
              className: 'max-w-[100px] xl:max-w-[140px]',
            },
            {
              label: breadcrumb.title,
              current: true,
              className: 'max-w-[110px] sm:max-w-[150px] xl:max-w-[200px]',
            },
          ]}
        />
        <span className="sm:hidden text-sm font-semibold text-text truncate">
          {breadcrumb.title}
        </span>
      </div>

      {/* Center: Command Center Search Trigger */}
      <div className="flex-1 min-w-0 max-w-xs md:max-w-sm lg:max-w-md mx-2 lg:mx-4 hidden md:block">
        <button
          type="button"
          onClick={onOpenCommandCenter}
          className="w-full min-w-0 flex items-center justify-between gap-2 sm:gap-3 px-3 py-1.5 rounded-lg border border-border-subtle bg-surface-100 hover:border-border-strong text-xs text-text-muted hover:text-text transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent group"
          aria-label="Open Command Center (⌘K)"
        >
          <div className="flex items-center gap-2 min-w-0">
            <SearchIcon size={14} className="text-text-dim shrink-0 group-hover:text-text" />
            <span className="truncate min-w-0">Search or jump to…</span>
          </div>
          <kbd className="font-mono text-xs text-text-dim border border-border-subtle rounded px-1.5 py-0.5 bg-surface shrink-0">
            ⌘K
          </kbd>
        </button>
      </div>

      {/* Right controls: Mobile search, Notifications, Theme, User profile */}
      <div className="flex items-center gap-1 sm:gap-1.5 shrink-0">
        {/* Mobile Search Button */}
        <button
          type="button"
          onClick={onOpenCommandCenter}
          className="md:hidden p-2 rounded-md text-text-muted hover:text-text hover:bg-surface-hover transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
          aria-label="Open Command Center"
        >
          <SearchIcon size={16} />
        </button>

        {/* Notifications Popover */}
        <div className="relative">
          <button
            type="button"
            onClick={() => {
              setDropdownOpen(false);
              setNotifOpen((prev) => !prev);
            }}
            aria-label="Notifications"
            aria-expanded={notifOpen}
            className="p-2 rounded-md text-text-muted hover:text-text hover:bg-surface-hover transition-colors relative focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
            title="Notifications"
          >
            <BellIcon size={16} />
            {unreadCount > 0 && (
              <span
                aria-label={`${unreadCount} unread`}
                className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-domain-ops"
              />
            )}
          </button>

          {notifOpen && (
            <>
              <button
                type="button"
                className="fixed inset-0 z-40 cursor-default"
                onClick={() => setNotifOpen(false)}
                aria-label="Close notifications menu"
              />
              <div
                role="dialog"
                aria-label="Notifications"
                className="absolute right-0 top-full mt-1.5 z-50 w-80 max-w-[calc(100vw-1.5rem)] rounded-xl border border-border bg-surface-elevated shadow-elevated overflow-hidden"
              >
                <div className="flex items-center justify-between px-4 py-3 border-b border-border-subtle">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-text">Notifications</span>
                    {unreadCount > 0 && (
                      <span className="text-xs px-1.5 py-0.5 rounded-full bg-surface-200 text-text-secondary tabular-nums">
                        {unreadCount}
                      </span>
                    )}
                  </div>
                  <Link
                    href={workspaceId ? `/workspace/${workspaceId}/notifications` : '/workspace'}
                    onClick={() => setNotifOpen(false)}
                    className="text-xs text-primary hover:underline"
                  >
                    View all
                  </Link>
                </div>
                <div className="max-h-72 overflow-y-auto overscroll-y-contain divide-y divide-border-subtle">
                  {loadingNotifs ? (
                    <div className="p-4 text-center text-xs text-text-muted">Loading…</div>
                  ) : notifications.length === 0 ? (
                    <div className="p-6 text-center text-xs text-text-muted">
                      No notifications yet.
                    </div>
                  ) : (
                    notifications.slice(0, 5).map((notif) => {
                      const rawDate =
                        (notif as unknown as { createdAt?: string }).createdAt ?? notif.created_at;
                      const parsed = rawDate ? new Date(rawDate) : null;
                      const dateText =
                        parsed && !Number.isNaN(parsed.getTime())
                          ? parsed.toLocaleDateString()
                          : '';
                      return (
                        <div
                          key={notif.id}
                          className="p-3 hover:bg-surface-hover transition-colors"
                        >
                          <div className="flex items-center justify-between text-xs text-text-muted mb-1">
                            <span className="font-medium capitalize">
                              {notif.channel.toLowerCase()}
                            </span>
                            {dateText && <span className="tabular-nums">{dateText}</span>}
                          </div>
                          <p className="text-xs font-medium text-text line-clamp-1">
                            {notif.subject || 'Notification'}
                          </p>
                          <p className="text-xs text-text-secondary line-clamp-2 mt-0.5">
                            {notif.body}
                          </p>
                        </div>
                      );
                    })
                  )}
                </div>
                <div className="p-2.5 border-t border-border-subtle text-center">
                  <Link
                    href={workspaceId ? `/workspace/${workspaceId}/approvals` : '/workspace'}
                    onClick={() => setNotifOpen(false)}
                    className="text-xs text-text-secondary hover:text-text transition-colors"
                  >
                    Review pending approvals
                  </Link>
                </div>
              </div>
            </>
          )}
        </div>

        {/* Theme Toggle Button */}
        <ThemeToggle />

        {/* User Account Avatar & Dropdown */}
        <div className="relative ml-0.5">
          <button
            type="button"
            onClick={() => {
              setNotifOpen(false);
              setDropdownOpen((prev) => !prev);
            }}
            className="flex items-center gap-2 p-1 sm:px-2 sm:py-1 rounded-lg hover:bg-surface-hover border border-transparent hover:border-border-subtle transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent cursor-pointer"
            title={user?.email ?? 'User account'}
            aria-label="User account menu"
            aria-expanded={dropdownOpen}
            aria-haspopup="true"
          >
            <div className="w-7 h-7 rounded-full bg-surface-100 border border-border flex items-center justify-center text-text font-mono text-xs font-medium shrink-0">
              {userInitials}
            </div>
            <span className="hidden sm:block text-xs font-medium text-text truncate max-w-[130px] md:max-w-[160px]">
              {user?.displayName || user?.email || 'Account'}
            </span>
            <ChevronDownIcon size={12} className="hidden sm:block text-text-dim" />
          </button>

          {dropdownOpen && (
            <>
              <button
                type="button"
                className="fixed inset-0 z-40 cursor-default"
                onClick={() => setDropdownOpen(false)}
                aria-label="Close user menu"
              />
              <div
                role="menu"
                aria-label="User account menu"
                className="absolute right-0 top-full mt-1.5 z-50 w-64 max-h-[calc(100dvh-5rem)] overflow-y-auto overscroll-contain rounded-xl border border-border bg-surface-elevated shadow-elevated py-2"
              >
                <div className="px-3.5 pb-3 pt-1 border-b border-border-subtle">
                  <div className="flex items-center gap-2.5">
                    <div className="w-8 h-8 rounded-full bg-surface-100 border border-border flex items-center justify-center text-text font-mono text-xs font-medium shrink-0">
                      {userInitials}
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-medium text-text truncate">
                        {user?.displayName || 'User'}
                      </p>
                      <p className="text-xs text-text-muted truncate">{user?.email}</p>
                    </div>
                  </div>
                  {currentWorkspace && (
                    <p className="mt-2 text-xs text-text-dim truncate">
                      Workspace:{' '}
                      <span className="text-text-secondary">{currentWorkspace.name}</span>
                    </p>
                  )}
                </div>

                <div className="py-1">
                  <Link
                    href={workspaceId ? `/workspace/${workspaceId}/profile` : '/workspace'}
                    className="flex items-center gap-2.5 px-3.5 py-2 text-xs text-text-secondary hover:text-text hover:bg-surface-hover transition-colors"
                    onClick={() => setDropdownOpen(false)}
                  >
                    <UserIcon size={14} />
                    <span>Profile</span>
                  </Link>
                  <Link
                    href={workspaceId ? `/workspace/${workspaceId}/settings` : '/workspace'}
                    className="flex items-center gap-2.5 px-3.5 py-2 text-xs text-text-secondary hover:text-text hover:bg-surface-hover transition-colors"
                    onClick={() => setDropdownOpen(false)}
                  >
                    <SettingsIcon size={14} />
                    <span>Workspace settings</span>
                  </Link>
                </div>

                <div className="border-t border-border-subtle my-1" />

                <button
                  type="button"
                  onClick={() => {
                    setDropdownOpen(false);
                    handleLogout();
                  }}
                  className="flex items-center gap-2.5 w-full px-3.5 py-2 text-xs text-error hover:bg-surface-hover transition-colors cursor-pointer"
                >
                  <LogOutIcon size={14} />
                  <span>Log out</span>
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </header>
  );
}
