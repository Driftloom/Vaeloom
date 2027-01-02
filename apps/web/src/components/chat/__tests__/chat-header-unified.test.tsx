import '@testing-library/jest-dom';
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { ChatHeader } from '../ChatHeader';
import { ChatSessionInspectorPopover } from '../ChatSessionInspectorPopover';

describe('ChatHeader Unified Architecture', () => {
  it('stays minimal when connected and shows warning badge only when disconnected', () => {
    const { rerender } = render(
      <ChatHeader
        workspaceId="212ed9ca-5a26-45b3-8bf2-28f77389c6a3"
        activeThreadTitle="Resume Review"
        connectionStatus="connected"
        drawerOpen={false}
        onToggleDrawer={jest.fn()}
        onNewChat={jest.fn()}
      />,
    );

    expect(screen.getByRole('heading', { level: 1, name: 'Chat' })).toBeInTheDocument();
    expect(screen.getByText('Resume Review')).toBeInTheDocument();
    expect(screen.queryByText('connected')).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Session Controls/i)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /New/i })).toBeInTheDocument();

    rerender(
      <ChatHeader
        workspaceId="212ed9ca-5a26-45b3-8bf2-28f77389c6a3"
        connectionStatus="disconnected"
        drawerOpen={false}
        onToggleDrawer={jest.fn()}
        onNewChat={jest.fn()}
      />,
    );

    expect(screen.getByRole('status')).toHaveTextContent('Offline');
  });

  it('opens ChatSessionInspectorPopover upward with context ring, durable mode, and vault shortcut', () => {
    const onDurableChange = jest.fn();
    const onToggleMemory = jest.fn();
    render(
      <ChatSessionInspectorPopover
        modelId="gemma4:31b"
        modelName="Gemma 4 31B"
        durableMode={false}
        onDurableModeChange={onDurableChange}
        totalTokens={4500}
        maxTokens={32768}
        onToggleMemoryDrawer={onToggleMemory}
      />,
    );

    const trigger = screen.getByLabelText('Session Controls');
    expect(trigger).toHaveTextContent('14%');
    fireEvent.click(trigger);

    expect(screen.getByText('Gemma 4 31B')).toBeInTheDocument();
    expect(screen.getByLabelText(/Durable Mode/i)).toBeInTheDocument();
    expect(screen.getByText(/Keep running across refreshes/i)).toBeInTheDocument();
    expect(screen.queryByText(/Active agents/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Memory Vault drawer/i }));
    expect(onToggleMemory).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});
