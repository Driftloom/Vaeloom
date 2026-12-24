'use client';

import React from 'react';
import { ErrorTracker, initErrorTracking } from './error-tracking';

interface ErrorTrackingBoundaryProps {
  children: React.ReactNode;
}

interface ErrorTrackingBoundaryState {
  hasError: boolean;
  reported: boolean;
}

export class ErrorTrackingBoundary extends React.Component<
  ErrorTrackingBoundaryProps,
  ErrorTrackingBoundaryState
> {
  private handleUnhandledRejection = (e: PromiseRejectionEvent): void => {
    const reason = e.reason instanceof Error ? e.reason : new Error(String(e.reason));
    ErrorTracker.captureError(reason, { kind: 'unhandledrejection' });
  };

  private handleWindowError = (e: ErrorEvent): void => {
    if (e.error) ErrorTracker.captureError(e.error, { kind: 'window.onerror' });
  };

  constructor(props: ErrorTrackingBoundaryProps) {
    super(props);
    this.state = { hasError: false, reported: false };
  }

  override componentDidMount(): void {
    // Initialize conditional client error tracking early when DSN is configured.
    initErrorTracking();
    // W-13: surface unhandled errors/rejections through the tracker façade.
    window.addEventListener('unhandledrejection', this.handleUnhandledRejection);
    window.addEventListener('error', this.handleWindowError);
  }

  override componentWillUnmount(): void {
    window.removeEventListener('unhandledrejection', this.handleUnhandledRejection);
    window.removeEventListener('error', this.handleWindowError);
  }

  static getDerivedStateFromError(): ErrorTrackingBoundaryState {
    return { hasError: true, reported: false };
  }

  override componentDidCatch(error: Error, errorInfo: React.ErrorInfo): void {
    const reported = ErrorTracker.captureError(error, {
      componentStack: errorInfo.componentStack ?? '',
    });
    this.setState({ reported });
  }

  override render(): React.ReactNode {
    if (this.state.hasError) {
      // Only claim a report was sent when captureError actually accepted the
      // report — promising "our team has been notified" while nothing leaves
      // the browser is a false statement, not a reassurance.
      const reported = this.state.reported;
      return (
        <div className="flex flex-col items-center justify-center min-h-[200px] p-8 text-center">
          <h3 className="text-lg font-semibold text-surface-900">Application Error</h3>
          <p className="mt-1 text-sm text-text-muted">
            {reported
              ? "An unexpected error occurred. We've sent a report to our team."
              : 'An unexpected error occurred. Please try again.'}
          </p>
          <button
            onClick={() => this.setState({ hasError: false, reported: false })}
            className="mt-4 btn-primary"
          >
            Try again
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
