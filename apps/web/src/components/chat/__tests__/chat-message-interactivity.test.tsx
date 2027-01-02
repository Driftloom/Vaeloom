import '@testing-library/jest-dom';
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';

jest.mock('react-markdown', () => {
  return function MockReactMarkdown({ children }: { children: React.ReactNode }) {
    return <div data-testid="markdown">{children}</div>;
  };
});
jest.mock('remark-gfm', () => () => {});

import { useAppMode } from '@/hooks/useAppMode';
import { ChatMessageItem } from '../ChatMessageItem';
import type { ChatMessage } from '../types';

jest.mock('@/hooks/useAppMode', () => ({
  useAppMode: jest.fn(() => ({ mode: 'workspace' })),
}));

const MSG_WITH_THOUGHT: ChatMessage = {
  id: 'msg-1',
  role: 'agent',
  text: '<thought>Analyzing candidate experience against ATS criteria...</thought>Here is the revised resume summary.',
  timestamp: new Date().toISOString(),
};

const MSG_STREAMING_THOUGHT: ChatMessage = {
  id: 'msg-2',
  role: 'agent',
  text: '<thought>Evaluating graph relationships for semantic match...',
  status: 'streaming',
  timestamp: new Date().toISOString(),
};

describe('ChatMessageItem Interactivity', () => {
  it('parses thought tag into collapsible thinking accordion', () => {
    render(
      <ChatMessageItem
        message={MSG_WITH_THOUGHT}
        agentColor="bg-action"
        onCopy={jest.fn()}
        onRetry={jest.fn()}
        onEdit={jest.fn()}
        onDelete={jest.fn()}
        onDecide={jest.fn()}
        onSend={jest.fn()}
      />,
    );

    expect(screen.getByText(/Thinking Process/i)).toBeInTheDocument();
    const accordionBtn = screen.getByRole('button', { name: /Toggle thinking process/i });
    expect(accordionBtn).toHaveAttribute('aria-expanded', 'false');

    // Content should not be visible before clicking toggle
    expect(
      screen.queryByText(/Analyzing candidate experience against ATS criteria/i),
    ).not.toBeInTheDocument();

    fireEvent.click(accordionBtn);
    expect(accordionBtn).toHaveAttribute('aria-expanded', 'true');
    expect(
      screen.getByText(/Analyzing candidate experience against ATS criteria/i),
    ).toBeInTheDocument();

    // Body content rendered outside the thought tag
    expect(screen.getByText(/Here is the revised resume summary/i)).toBeInTheDocument();
  });

  it('renders reasoning indicator when thought is streaming', () => {
    render(
      <ChatMessageItem
        message={MSG_STREAMING_THOUGHT}
        agentColor="bg-action"
        onCopy={jest.fn()}
        onRetry={jest.fn()}
        onEdit={jest.fn()}
        onDelete={jest.fn()}
        onDecide={jest.fn()}
        onSend={jest.fn()}
      />,
    );

    expect(screen.getByText(/Thinking Process/i)).toBeInTheDocument();
    expect(screen.getByText(/Reasoning/i)).toBeInTheDocument();
  });

  it('renders tool execution ladder with clean status and duration indicators', () => {
    const msgWithTools: ChatMessage = {
      id: 'msg-tools',
      role: 'agent',
      text: 'Execution complete.',
      timestamp: new Date().toISOString(),
      toolCalls: [
        { name: 'search_documents', status: 'done', kind: 'tool', latencyMs: 87 },
        { name: 'compile_ats_pdf', status: 'running', kind: 'tool' },
      ],
    };

    render(
      <ChatMessageItem
        message={msgWithTools}
        agentColor="bg-action"
        onCopy={jest.fn()}
        onRetry={jest.fn()}
        onEdit={jest.fn()}
        onDelete={jest.fn()}
        onDecide={jest.fn()}
        onSend={jest.fn()}
      />,
    );

    expect(screen.getByText('search_documents')).toBeInTheDocument();
    expect(screen.getByText('done · 87ms')).toBeInTheDocument();
    expect(screen.getByText('compile_ats_pdf')).toBeInTheDocument();
  });

  it('uses text-error-on-solid on destructive confirmation and hides actions while streaming empty text', () => {
    const { rerender } = render(
      <ChatMessageItem
        message={{
          id: 'msg-stream',
          role: 'agent',
          text: '',
          status: 'streaming',
          timestamp: '2027-01-02T04:45:00',
        }}
        agentColor="bg-action"
        onCopy={jest.fn()}
        onRetry={jest.fn()}
        onEdit={jest.fn()}
        onDelete={jest.fn()}
        onDecide={jest.fn()}
        onSend={jest.fn()}
        onPinToMemory={jest.fn()}
      />,
    );

    expect(screen.queryByRole('button', { name: 'Copy' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Save to Vault/i })).not.toBeInTheDocument();

    rerender(
      <ChatMessageItem
        message={{
          id: 'msg-done',
          role: 'agent',
          text: 'Hello',
          status: 'complete',
          timestamp: '2027-01-02T04:45:00',
        }}
        agentColor="bg-action"
        onCopy={jest.fn()}
        onRetry={jest.fn()}
        onEdit={jest.fn()}
        onDelete={jest.fn()}
        onDecide={jest.fn()}
        onSend={jest.fn()}
      />,
    );

    const timeEl = document.querySelector('time');
    expect(timeEl?.textContent).toBe(
      new Date('2027-01-02T04:45:00Z').toLocaleTimeString([], {
        hour: '2-digit',
        minute: '2-digit',
      }),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(screen.getByRole('button', { name: 'Confirm delete' })).toHaveClass(
      'bg-error',
      'text-error-on-solid',
    );
  });

  it('tucks Reasoning trace and Execution Plan inside Details in User mode and omits parallel for 1 subtask', () => {
    (useAppMode as jest.Mock).mockReturnValue({ mode: 'workspace' });
    const msg: ChatMessage = {
      id: 'msg-user-mode',
      role: 'agent',
      text: 'Hello there.',
      timestamp: '2027-01-02T04:45:00Z',
      phases: [{ kind: 'plan', label: 'Routed to conversation', at: '2027-01-02T04:45:00Z' }],
      plan: {
        subtasks: [{ title: 'Reply to greeting', agentAssigned: 'conversation' }],
        sequential: false,
      },
    };

    render(
      <ChatMessageItem
        message={msg}
        agentColor="bg-action"
        onCopy={jest.fn()}
        onRetry={jest.fn()}
        onEdit={jest.fn()}
        onDelete={jest.fn()}
        onDecide={jest.fn()}
        onSend={jest.fn()}
      />,
    );

    // Not shown inline in User mode
    expect(screen.queryByText(/Reasoning trace/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Execution Plan/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Details/i }));
    expect(screen.getByText(/Reasoning trace \(1 step\)/i)).toBeInTheDocument();
    expect(screen.getByText('Execution Plan (1 subtask)')).toBeInTheDocument();
    expect(screen.queryByText(/parallel/i)).not.toBeInTheDocument();
  });

  it('shows Reasoning trace and Execution Plan inline in Developer mode', () => {
    (useAppMode as jest.Mock).mockReturnValue({ mode: 'developer' });
    const msg: ChatMessage = {
      id: 'msg-dev-mode',
      role: 'agent',
      text: 'Done.',
      timestamp: '2027-01-02T04:45:00Z',
      phases: [{ kind: 'act', label: 'Ran tool', at: '2027-01-02T04:45:00Z' }],
      plan: {
        subtasks: [
          { title: 'Search', agentAssigned: 'job_search' },
          { title: 'Tailor', agentAssigned: 'resume' },
        ],
        sequential: false,
      },
    };

    render(
      <ChatMessageItem
        message={msg}
        agentColor="bg-action"
        onCopy={jest.fn()}
        onRetry={jest.fn()}
        onEdit={jest.fn()}
        onDelete={jest.fn()}
        onDecide={jest.fn()}
        onSend={jest.fn()}
      />,
    );

    expect(screen.getByText(/Reasoning trace \(1 step\)/i)).toBeInTheDocument();
    expect(screen.getByText('Execution Plan (2 subtasks · parallel)')).toBeInTheDocument();
  });
});
