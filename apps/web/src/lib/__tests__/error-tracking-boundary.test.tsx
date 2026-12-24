import '@testing-library/jest-dom';
import React from 'react';
import { render, screen } from '@testing-library/react';
import { ErrorTrackingBoundary } from '../error-tracking-boundary';
import { ErrorTracker } from '../error-tracking';

jest.mock('../error-tracking', () => ({
  initErrorTracking: jest.fn(() => true),
  ErrorTracker: { captureError: jest.fn() },
}));

function Thrower(): React.ReactNode {
  throw new Error('render boom');
}

describe('ErrorTrackingBoundary', () => {
  let consoleError: jest.SpyInstance;

  beforeEach(() => {
    jest.clearAllMocks();
    consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    consoleError.mockRestore();
  });

  it('claims a report was sent only when captureError returns true', () => {
    (ErrorTracker.captureError as jest.Mock).mockReturnValue(true);

    render(
      <ErrorTrackingBoundary>
        <Thrower />
      </ErrorTrackingBoundary>,
    );

    expect(ErrorTracker.captureError).toHaveBeenCalledTimes(1);
    expect(
      screen.getByText("An unexpected error occurred. We've sent a report to our team."),
    ).toBeInTheDocument();
  });

  it('avoids claiming a report was sent when captureError returns false', () => {
    (ErrorTracker.captureError as jest.Mock).mockReturnValue(false);

    render(
      <ErrorTrackingBoundary>
        <Thrower />
      </ErrorTrackingBoundary>,
    );

    expect(ErrorTracker.captureError).toHaveBeenCalledTimes(1);
    expect(screen.getByText('An unexpected error occurred. Please try again.')).toBeInTheDocument();
    expect(screen.queryByText(/sent a report/i)).not.toBeInTheDocument();
  });
});
