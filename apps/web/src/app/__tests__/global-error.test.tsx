import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import GlobalError from '../global-error';
import { captureError } from '@/lib/error-tracking';

jest.mock('@/lib/error-tracking', () => ({
  captureError: jest.fn(),
}));

describe('GlobalError boundary', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('reports once with digest and exposes retry and home recovery', () => {
    const err = Object.assign(new Error('Root crash'), { digest: 'xyz789' });
    const reset = jest.fn();

    // GlobalError returns <html>/<body>; render directly and inspect console-safe DOM.
    const spy = jest.spyOn(console, 'error').mockImplementation(() => {});
    render(<GlobalError error={err} reset={reset} />);
    spy.mockRestore();

    expect(captureError).toHaveBeenCalledTimes(1);
    expect(captureError).toHaveBeenCalledWith(err, { digest: 'xyz789', boundary: 'global-error' });
    expect(screen.getByText('Reference: xyz789')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go home' })).toHaveAttribute('href', '/');

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(reset).toHaveBeenCalledTimes(1);
  });
});
