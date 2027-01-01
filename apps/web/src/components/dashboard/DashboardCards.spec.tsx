import React from 'react';
import { render, screen } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { MorningBriefingCard } from './MorningBriefingCard';
import { AnticipationFeed } from './AnticipationFeed';
import { OnboardingChecklist } from '../onboarding/OnboardingChecklist';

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

  it('renders honest empty MorningBriefingCard without fake 0% warning or Blockers label', async () => {
    mockRequest.mockResolvedValue({
      briefingDate: '2027-01-01',
      topPriorities: [],
      realityGap: {
        alignmentScore: 0,
        discrepancyScore: 0,
        totalCommitments: 0,
        fulfilledCount: 0,
        commitments: [],
        behavioralInsights: [],
        frictionRecommendation: '',
      },
      resolvedFriction: [],
      openFriction: [],
      microLearning: null,
      createdAt: '2027-01-01T02:00:00Z',
    });

    renderWithSWR(<MorningBriefingCard workspaceId="ws-1" />);

    expect(
      await screen.findByText(/No workspace activity or commitments recorded yet/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Needs attention/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Blockers/i)).not.toBeInTheDocument();
    expect(screen.queryByText('0%')).not.toBeInTheDocument();
  });

  it('keeps Activity indexed separate from Blockers and shows No commitments when total is 0', async () => {
    mockRequest.mockResolvedValue({
      briefingDate: '2027-01-01',
      topPriorities: ['Review PR'],
      realityGap: {
        alignmentScore: 0,
        discrepancyScore: 0,
        totalCommitments: 0,
        fulfilledCount: 0,
        commitments: [],
        behavioralInsights: [],
        frictionRecommendation: 'Add 1-3 daily commitments in Memory Rollups.',
      },
      resolvedFriction: ['Indexed 2 memories and 1 actions'],
      openFriction: ['Missing API key'],
      microLearning: null,
      createdAt: '2027-01-01T02:00:00Z',
    });

    renderWithSWR(<MorningBriefingCard workspaceId="ws-1" />);

    expect(await screen.findByText('No commitments')).toBeInTheDocument();
    expect(screen.getByText('Activity indexed')).toBeInTheDocument();
    expect(screen.getByText('Blockers')).toBeInTheDocument();
    expect(screen.getByText('Missing API key')).toBeInTheDocument();
    expect(screen.queryByText('100%')).not.toBeInTheDocument();
  });

  it('shows Retry button when AnticipationFeed fails to load', async () => {
    mockListProposals.mockRejectedValue(new Error('network down'));

    renderWithSWR(<AnticipationFeed workspaceId="ws-1" />);

    expect(await screen.findByText('Could not load suggested next steps.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('marks Upload a document complete when document-actions returns { actions, total }', async () => {
    mockRequest.mockImplementation((url: string) => {
      if (url === '/workspaces') return Promise.resolve([{ id: 'ws-1', name: 'Demo' }]);
      if (url.endsWith('/document-actions')) {
        return Promise.resolve({ actions: [{ id: 'a1' }], total: 2 });
      }
      if (url.endsWith('/connectors')) return Promise.resolve([]);
      if (url.endsWith('/agent-actions')) return Promise.resolve([]);
      return Promise.resolve([]);
    });

    renderWithSWR(<OnboardingChecklist workspaceId="ws-1" />);

    expect(await screen.findByText('2 of 4 done')).toBeInTheDocument();
    const uploadLabel = screen.getByText('Upload a document');
    expect(uploadLabel.className).toContain('line-through');
  });
});
