import '@testing-library/jest-dom';
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { ChatEmptyState } from '../ChatEmptyState';

describe('Minimal Chat Empty State', () => {
  it('renders a calm heading and 3 plain natural-language starters with no static command wall', () => {
    const onSend = jest.fn();
    render(<ChatEmptyState commandsState="ready" onSend={onSend} />);

    expect(screen.getByText('What are you working on?')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Review my resume' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Search my notes' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Plan my job search' })).toBeInTheDocument();
    expect(screen.queryByText('Recommended starters')).not.toBeInTheDocument();
    expect(screen.queryByText('Agent commands')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Review my resume' }));
    expect(onSend).toHaveBeenCalledWith(
      'Review my master resume and suggest concrete improvements.',
    );
  });

  it('shows command load errors honestly without rendering fallback commands', () => {
    render(
      <ChatEmptyState
        commandsState="error"
        commandsError="Commands unavailable"
        onSend={jest.fn()}
      />,
    );
    expect(screen.getByText('Commands unavailable')).toBeInTheDocument();
  });

  it('shows Connect an AI provider CTA and provider errors when zero models are connected', () => {
    const onRefreshModels = jest.fn();
    render(
      <ChatEmptyState
        commandsState="ready"
        onSend={jest.fn()}
        workspaceId="ws-abc"
        hasModels={false}
        modelsLoading={false}
        onRefreshModels={onRefreshModels}
        providers={[
          {
            id: 'openai',
            label: 'OpenAI',
            status: 'error',
            modelCount: 0,
            error: 'OpenAI returned HTTP 401',
          },
        ]}
      />,
    );

    expect(screen.getByTestId('chat-no-models-empty-state')).toBeInTheDocument();
    expect(screen.getByText('Connect an AI provider to start chatting')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Add API key/i })).toHaveAttribute(
      'href',
      '/workspace/ws-abc/settings?tab=byok',
    );
    expect(screen.getByText(/OpenAI returned HTTP 401/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Refresh models/i }));
    expect(onRefreshModels).toHaveBeenCalledTimes(1);
  });
});
