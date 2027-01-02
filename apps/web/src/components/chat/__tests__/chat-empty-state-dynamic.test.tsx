import '@testing-library/jest-dom';
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { ChatEmptyState } from '../ChatEmptyState';

describe('Minimal Chat Empty State', () => {
  it('renders a calm heading and 3 plain natural-language starters with no static command wall', () => {
    const onSend = jest.fn();
    render(
      <ChatEmptyState
        commands={[
          { trigger: '/ats', desc: 'Run ATS audit', agent: 'ats', description: 'Run ATS audit' },
        ]}
        commandsState="ready"
        onPickCommand={jest.fn()}
        onSend={onSend}
        activeAgent="auto"
      />,
    );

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
        commands={[]}
        commandsState="error"
        commandsError="Commands unavailable"
        onPickCommand={jest.fn()}
        onSend={jest.fn()}
      />,
    );
    expect(screen.getByText('Commands unavailable')).toBeInTheDocument();
  });
});
