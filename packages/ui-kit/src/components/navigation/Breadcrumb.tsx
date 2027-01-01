import React from 'react';

import { ChevronRightIcon } from '../../icons';
import { MIN_TOUCH_TARGET } from '../layout/touchTarget';

export interface BreadcrumbItem {
  label: string;
  href?: string;
  current?: boolean;
  className?: string;
  itemClassName?: string;
}

export interface BreadcrumbLinkProps {
  href: string;
  className?: string;
  children: React.ReactNode;
}

export interface BreadcrumbProps {
  items: BreadcrumbItem[];
  className?: string;
  /** Optional router link component (e.g. Next.js `Link`) to avoid full-page reloads. */
  linkComponent?: React.ComponentType<BreadcrumbLinkProps>;
}

export function Breadcrumb({ items, className = '', linkComponent }: BreadcrumbProps) {
  const LinkEl = linkComponent;
  return (
    <nav
      aria-label="Breadcrumb"
      className={`flex items-center text-xs text-text-muted min-w-0 shrink ${className}`}
    >
      <ol className="flex items-center space-x-1.5 list-none m-0 p-0 min-w-0">
        {items.map((item, index) => {
          const isLast = index === items.length - 1 || item.current;
          const linkClass = `inline-flex items-center text-text-secondary hover:text-text transition-colors truncate min-w-0 rounded focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-background ${
            item.className ?? 'max-w-[150px]'
          } ${MIN_TOUCH_TARGET}`;
          return (
            <li
              key={index}
              className={`flex items-center space-x-1.5 min-w-0 ${item.itemClassName ?? ''}`}
            >
              {index > 0 && (
                <span className="text-text-dim shrink-0" aria-hidden="true">
                  <ChevronRightIcon size={12} />
                </span>
              )}
              {isLast || !item.href ? (
                <span
                  className={`font-medium text-text truncate min-w-0 ${
                    item.className ?? 'max-w-[200px]'
                  }`}
                  aria-current={isLast ? 'page' : undefined}
                >
                  {item.label}
                </span>
              ) : LinkEl ? (
                <LinkEl href={item.href} className={linkClass}>
                  {item.label}
                </LinkEl>
              ) : (
                <a href={item.href} className={linkClass}>
                  {item.label}
                </a>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
