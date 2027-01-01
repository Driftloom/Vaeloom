import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { CommandCenter } from './CommandCenter';

const mockPush = jest.fn();
const mockReplace = jest.fn();
const mockLogout = jest.fn();
const mockToggleTheme = jest.fn();
const mockSearchAll = jest.fn();

jest.mock('next/navigation', () => ({
  useRouter: () => ({
    push: mockPush,
    replace: mockReplace,
  }),
  usePathname: () => '/workspace/ws-1/memory',
}));

jest.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    logout: mockLogout,
    me: { capabilities: { enterprise: false } },
  }),
}));

jest.mock('../../hooks/useTheme', () => ({
  useTheme: () => ({
    theme: 'dark',
    toggleTheme: mockToggleTheme,
  }),
}));

jest.mock('@/lib/api-client', () => ({
  searchApi: {
    all: (...args: unknown[]) => mockSearchAll(...args),
  },
}));

describe('CommandCenter', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    localStorage.clear();
  });

  it('shows Calm Carbon/Crisp Paper theme labels and navigates with keyboard', () => {
    const onClose = jest.fn();
    render(<CommandCenter open={true} onClose={onClose} />);

    expect(screen.getByText('Switch theme to Crisp Paper')).toBeInTheDocument();
    expect(screen.getByText('Current: Calm Carbon')).toBeInTheDocument();

    const input = screen.getByRole('textbox', { name: 'Command search' });
    fireEvent.change(input, { target: { value: 'documents' } });

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(mockPush).toHaveBeenCalledWith('/workspace/ws-1/documents');
  });

  it('deep-links document search results to /workspace/:id/documents/:docId', async () => {
    jest.useFakeTimers();
    mockSearchAll.mockResolvedValue({
      results: [
        {
          id: 'doc-42',
          text: 'Architecture Spec',
          source: 'document',
          score: 0.91,
        },
      ],
    });

    const onClose = jest.fn();
    render(<CommandCenter open={true} onClose={onClose} />);

    const input = screen.getByRole('textbox', { name: 'Command search' });
    fireEvent.change(input, { target: { value: 'Architecture' } });

    await act(async () => {
      jest.advanceTimersByTime(300);
    });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Architecture Spec/i })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /Architecture Spec/i }));
    expect(mockPush).toHaveBeenCalledWith('/workspace/ws-1/documents/doc-42');
    expect(onClose).toHaveBeenCalledTimes(1);

    jest.useRealTimers();
  });

  it('surfaces recent commands first when query is empty', () => {
    localStorage.setItem('vaeloom.commandCenter.recent', JSON.stringify(['nav-help']));
    render(<CommandCenter open={true} onClose={jest.fn()} />);

    const helpBtn = screen.getByRole('button', { name: /^Help\b/i });
    const createAgentBtn = screen.getByRole('button', { name: /Create agent/i });
    expect(
      helpBtn.compareDocumentPosition(createAgentBtn) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it('exposes command rows as accessible buttons', () => {
    render(<CommandCenter open={true} onClose={jest.fn()} />);
    const buttons = screen.getAllByRole('button');
    expect(buttons.length).toBeGreaterThan(10);
  });
});
