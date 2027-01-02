import '@testing-library/jest-dom';
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { ChatSquadPopover } from '../ChatSquadPopover';

describe('ChatSquadPopover', () => {
  it('opens, applies a preset, toggles a specialist, clears, and closes on Escape', () => {
    const onToggleAgent = jest.fn();
    const onSelectSquad = jest.fn();
    render(
      <ChatSquadPopover
        selectedSquad={[]}
        onToggleAgent={onToggleAgent}
        onSelectSquad={onSelectSquad}
      />,
    );

    const trigger = screen.getByTestId('chat-squad-popover-trigger');
    expect(trigger).toHaveAttribute('aria-expanded', 'false');

    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('chat-squad-popover')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('squad-popover-toggle-resume'));
    expect(onToggleAgent).toHaveBeenCalledWith('resume');

    fireEvent.click(screen.getByRole('button', { name: 'ATS & Resume Duo' }));
    expect(onSelectSquad).toHaveBeenCalledWith(['ats', 'resume']);

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByTestId('chat-squad-popover')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('shows selected count and Clear action when squad has members', () => {
    const onSelectSquad = jest.fn();
    render(
      <ChatSquadPopover
        selectedSquad={['resume', 'ats']}
        onToggleAgent={jest.fn()}
        onSelectSquad={onSelectSquad}
        defaultOpen
      />,
    );

    expect(screen.getByTestId('chat-squad-popover-trigger')).toHaveAttribute(
      'aria-label',
      'Squad: 2 selected',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    expect(onSelectSquad).toHaveBeenCalledWith([]);
  });

  it('filters out unavailable connector agents like slack when catalog is loaded', () => {
    const onSelectSquad = jest.fn();
    render(
      <ChatSquadPopover
        selectedSquad={[]}
        onToggleAgent={jest.fn()}
        onSelectSquad={onSelectSquad}
        defaultOpen
        catalog={[
          { name: 'resume', mission: 'Resume', isCanonical: true, tools: [], toolNames: [] },
          { name: 'ats', mission: 'ATS', isCanonical: true, tools: [], toolNames: [] },
          { name: 'planning', mission: 'Planning', isCanonical: true, tools: [], toolNames: [] },
          {
            name: 'job_search',
            mission: 'Job search',
            isCanonical: true,
            tools: [],
            toolNames: [],
          },
        ]}
      />,
    );

    expect(screen.queryByTestId('squad-popover-toggle-slack')).not.toBeInTheDocument();
    expect(screen.getByTestId('squad-popover-toggle-resume')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Campaign Squad' }));
    expect(onSelectSquad).toHaveBeenCalledWith(['planning', 'job_search', 'resume', 'ats']);
  });
});
