import React from 'react';
import { render, screen } from '@testing-library/react';
import { DataModeBanner } from './DataModeBanner';

jest.mock('next/navigation', () => ({
  usePathname: () => '/workspace/ws-1',
}));

describe('DataModeBanner', () => {
  it('renders nothing for live mode', () => {
    const { container } = render(<DataModeBanner mode="live" />);
    expect(container.firstChild).toBeNull();
  });

  it('renders calm sample-data notice for synthetic mode', () => {
    render(<DataModeBanner mode="synthetic" message="Using generated job listings." />);
    expect(screen.getByRole('status')).toHaveAttribute('aria-live', 'polite');
    expect(screen.getByText('Sample data:')).toBeInTheDocument();
    expect(screen.getByText('Using generated job listings.')).toBeInTheDocument();
  });

  it('renders preview notice for preview mode', () => {
    render(<DataModeBanner mode="preview" />);
    expect(screen.getByText('Preview:')).toBeInTheDocument();
  });

  it('renders not-connected notice for stub mode', () => {
    render(<DataModeBanner mode="stub" />);
    expect(screen.getByText('Not connected:')).toBeInTheDocument();
  });
});
