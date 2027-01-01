import React from 'react';
import { render, screen, fireEvent, act, waitFor } from '@testing-library/react';
import WorkspaceIndexPage from './page';

const mockReplace = jest.fn();
const mockRouter = { replace: mockReplace };
const mockMe = jest.fn();
const mockCreateWorkspace = jest.fn();

jest.mock('next/navigation', () => ({
  useRouter: () => mockRouter,
}));

jest.mock('@/lib/api', () => ({
  api: {
    me: () => mockMe(),
    createWorkspace: (...args: unknown[]) => mockCreateWorkspace(...args),
  },
  ApiError: class ApiError extends Error {
    status: number;
    code?: string;
    constructor(message: string, status: number, code?: string) {
      super(message);
      this.status = status;
      this.code = code;
    }
  },
  clearToken: jest.fn(),
  clearRefreshToken: jest.fn(),
  setToken: jest.fn(),
}));

jest.mock('@/lib/navigation', () => ({
  navigateTo: jest.fn(),
}));

describe('WorkspaceIndexPage', () => {
  beforeEach(() => {
    jest.useFakeTimers();
    jest.clearAllMocks();
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it('retries api.me() in place when Retry is clicked after the slow-start notice', async () => {
    let resolveSecond: ((value: unknown) => void) | undefined;
    mockMe
      .mockImplementationOnce(() => new Promise(() => {}))
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSecond = resolve;
          }),
      );

    render(<WorkspaceIndexPage />);
    expect(mockMe).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Opening workspace…')).toBeInTheDocument();

    act(() => {
      jest.advanceTimersByTime(4000);
    });

    expect(
      screen.getByText('This is taking longer than usual. The server may still be waking up.'),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(mockMe).toHaveBeenCalledTimes(2);

    await act(async () => {
      resolveSecond?.({ workspaces: [{ id: 'ws-ready' }] });
    });

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith('/workspace/ws-ready');
    });
  });
});
