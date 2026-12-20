import '@testing-library/jest-dom';
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import useSWR from 'swr';
import ApprovalsPage from '../page';

jest.mock('next/navigation', () => ({
  useParams: () => ({ workspaceId: 'ws-1' }),
}));

jest.mock('swr', () => ({
  __esModule: true,
  default: jest.fn(),
}));

jest.mock('@/lib/api-client', () => ({
  approvalApi: {
    list: jest.fn(),
    approve: jest.fn(),
    reject: jest.fn(),
  },
}));

describe('ApprovalsPage empty state', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  function mockData(data: unknown) {
    (useSWR as jest.Mock).mockReturnValue({
      data,
      error: undefined,
      isLoading: false,
      mutate: jest.fn(),
    });
  }

  it('names the active agent filter when the current status tab has no matches', () => {
    mockData({
      items: [
        {
          id: 'approval-1',
          agentName: 'Gmail Agent',
          actionType: 'send_email',
          status: 'pending',
        },
      ],
      total: 1,
    });

    render(<ApprovalsPage />);

    fireEvent.change(screen.getByLabelText('Filter approvals by agent'), {
      target: { value: 'Gmail Agent' },
    });

    mockData({ items: [], total: 0 });
    fireEvent.click(screen.getByRole('tab', { name: 'Approved' }));

    expect(screen.getByText('No approved approvals from Gmail Agent')).toBeInTheDocument();
    expect(
      screen.getByText(
        'No approved approvals match this agent. Choose "All agents" to see everything.',
      ),
    ).toBeInTheDocument();
  });

  it('keeps the generic inbox copy when no agent filter is active', () => {
    mockData({ items: [], total: 0 });

    render(<ApprovalsPage />);

    expect(screen.getByText('No pending approvals')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Agent suggestions will appear here — File renames, Gmail drafts, Schedule events, and Job applications. All are reversible via History.',
      ),
    ).toBeInTheDocument();
  });
});
