import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { ToastProvider, computeToastDwellMs, useToast } from './Toast';

function Probe({
  title = 'Saved',
  detail = 'Correction applied',
}: {
  title?: string;
  detail?: string;
}) {
  const { toast } = useToast();
  return <button onClick={() => toast({ tone: 'success', title, detail })}>fire</button>;
}

describe('ToastProvider', () => {
  beforeEach(() => {
    jest.useFakeTimers();
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it('computes dwell time with the readability floor max(4s, words*400ms + 2s)', () => {
    expect(computeToastDwellMs('Saved')).toBe(4000);
    expect(computeToastDwellMs('Saved', 'Correction applied')).toBe(4000);
    expect(
      computeToastDwellMs(
        'Sync failed',
        'Could not reach the remote repository after three attempts',
      ),
    ).toBe(2000 + 11 * 400);
  });

  it('renders a unified ui-kit toast on trigger and dismisses after dwell time', async () => {
    render(
      <ToastProvider>
        <Probe />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'fire' }));
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    expect(screen.getByText('Correction applied')).toBeInTheDocument();

    act(() => {
      jest.advanceTimersByTime(4100);
    });
    await waitFor(() => {
      expect(screen.queryByText('Saved')).not.toBeInTheDocument();
    });
  });

  it('dismisses the latest toast on Escape', async () => {
    render(
      <ToastProvider>
        <Probe title="First" detail="Done" />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'fire' }));
    expect(await screen.findByText('First')).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByText('First')).not.toBeInTheDocument();
    });
  });

  it('announces the notification region politely', () => {
    render(
      <ToastProvider>
        <Probe />
      </ToastProvider>,
    );
    expect(screen.getByRole('region', { name: 'Notifications' })).toHaveAttribute(
      'aria-live',
      'polite',
    );
  });
});
