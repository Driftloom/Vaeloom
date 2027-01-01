import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import RootError from '../error';
import { captureError } from '@/lib/error-tracking';

jest.mock('@/lib/error-tracking', () => ({
  captureError: jest.fn(),
}));

describe('RootError boundary', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('reports the error once via useEffect and does not re-report on re-render', () => {
    const err = Object.assign(new Error('Boom'), { digest: 'abc123' });
    const reset = jest.fn();

    const { rerender } = render(<RootError error={err} reset={reset} />);
    expect(captureError).toHaveBeenCalledTimes(1);
    expect(captureError).toHaveBeenCalledWith(err, { digest: 'abc123', boundary: 'root-error' });

    rerender(<RootError error={err} reset={reset} />);
    expect(captureError).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(reset).toHaveBeenCalledTimes(1);
  });
});
