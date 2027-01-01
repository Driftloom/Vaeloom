'use client';

import React, { useEffect } from 'react';
import Link from 'next/link';
import { ErrorState } from '@/components/shared/ErrorState';
import { captureError } from '@/lib/error-tracking';

export default function RootError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    captureError(
      error,
      error.digest ? { digest: error.digest, boundary: 'root-error' } : { boundary: 'root-error' },
    );
  }, [error]);

  return (
    <div className="min-h-screen flex flex-col items-center justify-center bg-background px-4 gap-4">
      <ErrorState
        title="Something went wrong"
        message={error.message || 'An unexpected error occurred while loading this page.'}
        code={error.digest}
        onRetry={reset}
        actionText="Try again"
        className="my-0"
      />
      <Link href="/" className="text-sm text-text-muted hover:text-text transition-colors">
        Go home
      </Link>
    </div>
  );
}
