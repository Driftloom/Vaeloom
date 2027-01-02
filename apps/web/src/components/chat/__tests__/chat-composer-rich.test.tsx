import '@testing-library/jest-dom';
import React from 'react';
import { render, screen } from '@testing-library/react';
import { ChatComposer } from '../ChatComposer';

describe('ChatComposer Rich Capabilities', () => {
  it('omits dead voice input control, renders accessible token gauge, and hides quick pills when requested', () => {
    render(
      <ChatComposer
        value="Hello world"
        onChange={jest.fn()}
        onSubmit={jest.fn()}
        onStop={jest.fn()}
        busy={false}
        commands={[]}
        commandsState="ready"
        mentionTargets={[]}
        selectedAgent="auto"
        onSelectAgent={jest.fn()}
        attachment={null}
        onAttachment={jest.fn()}
        maxLength={10000}
        showQuickPills={false}
      />,
    );

    expect(screen.queryByLabelText(/Voice Input/i)).not.toBeInTheDocument();
    expect(screen.getByText(/~3 tok · 11\/10000/i)).toBeInTheDocument();
    expect(screen.queryByText(/Tailor Resume/i)).not.toBeInTheDocument();
  });

  it('renders stop button with high-contrast text-error-on-solid when busy', () => {
    render(
      <ChatComposer
        value=""
        onChange={jest.fn()}
        onSubmit={jest.fn()}
        onStop={jest.fn()}
        busy={true}
        commands={[]}
        commandsState="ready"
        mentionTargets={[]}
        selectedAgent="auto"
        onSelectAgent={jest.fn()}
        attachment={null}
        onAttachment={jest.fn()}
        maxLength={10000}
      />,
    );

    const stopBtn = screen.getByRole('button', { name: /Stop generation/i });
    expect(stopBtn).toHaveClass('bg-error', 'text-error-on-solid');
  });
});
