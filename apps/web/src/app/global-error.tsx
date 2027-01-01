'use client';

import React, { useEffect } from 'react';
import { captureError } from '@/lib/error-tracking';

/**
 * App Router root error boundary.
 * Renders outside RootLayout providers, so it must supply its own <html>/<body>
 * and inline theme-safe colors without relying on ToastProvider or ThemeProvider.
 */
export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    captureError(
      error,
      error.digest
        ? { digest: error.digest, boundary: 'global-error' }
        : { boundary: 'global-error' },
    );
  }, [error]);

  return (
    <html lang="en" className="dark">
      <body className="min-h-screen bg-[#0d0d10] text-[#f2f2f5] font-sans antialiased flex items-center justify-center p-6">
        <main className="w-full max-w-md rounded-xl border border-[#2a2a32] bg-[#141418] p-6 space-y-4">
          <div className="space-y-1.5">
            <h1 className="text-lg font-semibold tracking-tight text-[#f2f2f5]">
              Something went wrong
            </h1>
            <p className="text-sm leading-relaxed text-[#9295a4]">
              Vaeloom hit an unexpected problem while rendering this page. You can retry or return
              home.
            </p>
            {error.digest && (
              <p className="text-xs font-mono text-[#828594]">Reference: {error.digest}</p>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button
              type="button"
              onClick={reset}
              className="inline-flex items-center justify-center rounded-lg bg-[#f2f2f5] px-4 py-2 text-sm font-medium text-[#0d0d10] hover:bg-[#e2e2e8] focus:outline-hidden focus-visible:ring-2 focus-visible:ring-[#e4e4ea] focus-visible:ring-offset-2 focus-visible:ring-offset-[#141418]"
            >
              Try again
            </button>
            {/* eslint-disable-next-line @next/next/no-html-link-for-pages -- RootLayout crashed; hard navigation avoids a broken client router context. */}
            <a
              href="/"
              className="inline-flex items-center justify-center rounded-lg border border-[#2a2a32] bg-transparent px-4 py-2 text-sm font-medium text-[#f2f2f5] hover:bg-[#1c1c22] focus:outline-hidden focus-visible:ring-2 focus-visible:ring-[#e4e4ea] focus-visible:ring-offset-2 focus-visible:ring-offset-[#141418]"
            >
              Go home
            </a>
          </div>
        </main>
      </body>
    </html>
  );
}
