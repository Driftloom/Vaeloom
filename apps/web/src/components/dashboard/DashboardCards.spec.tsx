import React from 'react';
import { render, screen } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { MorningBriefingCard } from './MorningBriefingCard';
import { AnticipationFeed } from './AnticipationFeed';

const mockRequest = jest.fn();
const mockListProposals = jest.fn();

jest.mock('@/lib/api', () => ({
  request: (...args: unknown[]) => mockRequest(...args),
  api: {
    anticipation: {
      listProposals: (...args: unknown[]) => mockListProposals(...args),
      scan: jest.fn(),
      acceptProposal: jest.fn(),
      dismissProposal: jest.fn(),
    },
  },
}));

function renderWithSWR(ui: React.ReactElement) {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>{ui}</SWRConfig>,
  );
}

describe('SP-06 Dashboard components', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('renders MorningBriefingCard in plain language without buzzwords, emojis, or drift-alert red pill', async () => {
    mockRequest.mockResolvedValue({
      briefingDate: '2027-01-01',
      topPriorities: ['Finish API spec review', 'Submit resume draft'],
      realityGap: {
        alignmentScore: 0.4,
        discrepancyScore: 0.6,
        totalCommitments: 5,
        fulfilledCount: 2,
        commitments: [],
        behavioralInsights: [],
        frictionRecommendation: 'Protect one uninterrupted block for unfinished commitments.',
      },
      resolvedFriction: ['Fixed CI check'],
      openFriction: ['Pending review'],
      microLearning: {
        title: 'Single-tasking blocks',
        concept: 'Batching checks reduces context switching.',
        actionableTakeaway: 'Mute notifications for 45 minutes.',
        estimatedReadSeconds: 30,
      },
      createdAt: '2027-01-01T02:00:00Z',
    });

    renderWithSWR(<MorningBriefingCard workspaceId="ws-1" />);

    expect(await screen.findByText("Today's briefing")).toBeInTheDocument();
    expect(screen.getByText('Read-only summary')).toBeInTheDocument();
    expect(screen.getByText('Needs attention')).toBeInTheDocument();
    expect(screen.getByText('Finish API spec review')).toBeInTheDocument();
    expect(screen.getByText('Single-tasking blocks')).toBeInTheDocument();
    expect(screen.queryByText(/DRIFT ALERT/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Focus Architecture/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/MICRO-LEARNING NUDGE/i)).not.toBeInTheDocument();
  });

  it('renders AnticipationFeed without PIOS DAEMON jargon and uses semantic Approve/Dismiss controls', async () => {
    mockListProposals.mockResolvedValue({
      total: 1,
      proposals: [
        {
          id: 'prop-1',
          triggerType: 'APPLICATION_DEADLINE',
          title: 'Follow up on Backend Engineer application',
          summary: 'Three days since submission with no response.',
          proposedAction: 'draft_email',
          actionPayload: {},
          urgency: 'HIGH',
          status: 'PENDING',
          relevanceScore: 0.87,
          createdAt: '2027-01-01T08:00:00Z',
        },
      ],
    });

    renderWithSWR(<AnticipationFeed workspaceId="ws-1" />);

    expect(await screen.findByText('Suggested next steps')).toBeInTheDocument();
    expect(screen.getByText('Follow up on Backend Engineer application')).toBeInTheDocument();
    expect(screen.getByText('High')).toBeInTheDocument();
    expect(screen.getByText('87% match')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Dismiss' })).toBeInTheDocument();
    expect(screen.queryByText(/PIOS DAEMON/i)).not.toBeInTheDocument();
  });
});
