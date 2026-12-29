import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import WorkspaceIndexPage from '../page';
import { api, ApiError, clearToken, clearRefreshToken } from '@/lib/api';
import { navigateTo } from '@/lib/navigation';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: jest.fn(), push: jest.fn() }),
}));

jest.mock('@/lib/navigation', () => ({
  navigateTo: jest.fn(),
}));

jest.mock('@/lib/api', () => {
  const actual = jest.requireActual('@/lib/api');
  return {
    ...actual,
    api: {
      ...actual.api,
      me: jest.fn(),
      createWorkspace: jest.fn(),
    },
    clearToken: jest.fn(),
    clearRefreshToken: jest.fn(),
    setToken: jest.fn(),
  };
});

describe('WorkspaceIndexPage stale cookie recovery', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('routes 403 tenant_suspended to /session-expired so HttpOnly cookies are cleared', async () => {
    (api.me as jest.Mock).mockRejectedValueOnce(
      new ApiError(403, 'Tenant suspended', 'tenant_suspended'),
    );

    render(<WorkspaceIndexPage />);

    await waitFor(() => {
      expect(navigateTo).toHaveBeenCalledWith('/session-expired');
    });
  });

  it('routes Sign in recovery button to /session-expired so HttpOnly cookies are cleared', async () => {
    (api.me as jest.Mock).mockRejectedValueOnce(new ApiError(502, 'Bad gateway', 'bad_gateway'));

    render(<WorkspaceIndexPage />);

    const btn = await screen.findByRole('button', { name: 'Sign in' });
    fireEvent.click(btn);

    expect(clearToken).toHaveBeenCalled();
    expect(clearRefreshToken).toHaveBeenCalled();
    expect(navigateTo).toHaveBeenCalledWith('/session-expired');
  });

  it.each([
    ['401 unauthenticated', new ApiError(401, 'Not authenticated', 'not_authenticated')],
    ['403 tenant_suspended', new ApiError(403, 'Tenant suspended', 'tenant_suspended')],
  ])('ignores %s rejection after effect cleanup', async (_label, rejection) => {
    let rejectMe!: (reason: unknown) => void;
    (api.me as jest.Mock).mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          rejectMe = reject;
        }),
    );

    const { unmount } = render(<WorkspaceIndexPage />);
    await waitFor(() => expect(api.me).toHaveBeenCalledTimes(1));
    unmount();
    rejectMe(rejection);
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(clearToken).not.toHaveBeenCalled();
    expect(clearRefreshToken).not.toHaveBeenCalled();
    expect(navigateTo).not.toHaveBeenCalled();
  });
});
