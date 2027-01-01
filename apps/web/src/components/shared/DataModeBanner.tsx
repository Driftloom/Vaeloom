'use client';

import React from 'react';
import { usePathname } from 'next/navigation';
import { resolveRoute, type DataMode } from '@/lib/route-manifest';
import { AlertCircleIcon } from '@vaeloom/ui-kit';

export type BannerDataMode = DataMode | 'synthetic';

export interface DataModeBannerProps {
  mode?: BannerDataMode;
  className?: string;
  message?: string;
}

export function DataModeBanner({ mode, className = '', message }: DataModeBannerProps) {
  const pathname = usePathname();
  const route = resolveRoute(pathname || '');
  const activeMode: BannerDataMode = mode || route?.dataMode || 'live';

  if (activeMode === 'live') {
    return null;
  }

  if (activeMode === 'synthetic') {
    return (
      <div
        role="status"
        aria-live="polite"
        className={`mb-5 flex items-start gap-2.5 rounded-lg border border-warning/30 bg-warning/10 px-3.5 py-2.5 text-xs text-warning ${className}`}
      >
        <AlertCircleIcon size={15} className="text-warning shrink-0 mt-0.5" />
        <div className="flex-1 leading-relaxed">
          <span className="font-semibold text-warning mr-1.5">Sample data:</span>
          <span className="text-text-secondary">
            {message ||
              'Showing generated or fallback items because a live provider is not configured in this environment.'}
          </span>
        </div>
      </div>
    );
  }

  if (activeMode === 'preview') {
    return (
      <div
        role="status"
        aria-live="polite"
        className={`mb-5 flex items-start gap-2.5 rounded-lg border border-warning/30 bg-warning/10 px-3.5 py-2.5 text-xs text-warning ${className}`}
      >
        <AlertCircleIcon size={15} className="text-warning shrink-0 mt-0.5" />
        <div className="flex-1 leading-relaxed">
          <span className="font-semibold text-warning mr-1.5">Preview:</span>
          <span className="text-text-secondary">
            {message ||
              'This screen shows simulated workflows. External actions and live provider changes are disabled here.'}
          </span>
        </div>
      </div>
    );
  }

  if (activeMode === 'stub' || activeMode === 'dead') {
    return (
      <div
        role="status"
        aria-live="polite"
        className={`mb-5 flex items-start gap-2.5 rounded-lg border border-error/30 bg-error/10 px-3.5 py-2.5 text-xs text-error ${className}`}
      >
        <AlertCircleIcon size={15} className="text-error shrink-0 mt-0.5" />
        <div className="flex-1 leading-relaxed">
          <span className="font-semibold text-error mr-1.5">Not connected:</span>
          <span className="text-text-secondary">
            {message || 'This page is not connected to a backend service in this deployment.'}
          </span>
        </div>
      </div>
    );
  }

  return null;
}
