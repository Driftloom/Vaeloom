import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import WorkspaceInvitePage from '../page';
import SignupPage from '../../../(auth)/signup/page';
import { useAuth } from '@/hooks/useAuth';
import { workspaceApi } from '@/lib/api-client';
import { api } from '@/lib/api';

jest.mock('next/navigation', () => ({
  useRouter: jest.fn(),
  useParams: jest.fn(),
  useSearchParams: jest.fn(),
}));

jest.mock('@/hooks/useAuth', () => ({
  useAuth: jest.fn(),
}));

jest.mock('@/lib/api', () => ({
  api: { listWorkspaces: jest.fn(), me: jest.fn() },
  ApiError: class MockApiError extends Error {
    status: number;
    code?: string;
    constructor(status: number, message: string) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
    }
  },
}));

jest.mock('@/lib/api-client', () => ({
  workspaceApi: { acceptInvitation: jest.fn(), declineInvitation: jest.fn() },
  ApiError: class MockApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
    }
  },
}));

jest.mock('@/lib/supabase/client', () => ({
  createClient: jest.fn(),
  isSupabaseConfigured: jest.fn(() => false),
}));

const TOKEN = 'inv-token-abc123';

let mockRouterPush: jest.Mock;

function setAuthState(state: Partial<ReturnType<typeof useAuth>>) {
  (useAuth as jest.Mock).mockReturnValue({
    isAuthenticated: false,
    loading: false,
    signup: jest.fn().mockResolvedValue(undefined),
    ...state,
  });
}

beforeEach(() => {
  jest.clearAllMocks();
  mockRouterPush = jest.fn();
  (useRouter as jest.Mock).mockReturnValue({ push: mockRouterPush, replace: jest.fn() });
  (useParams as jest.Mock).mockReturnValue({ token: TOKEN });
  (useSearchParams as jest.Mock).mockReturnValue({
    get: (key: string) => (key === 'invitation_token' ? TOKEN : null),
  });
  setAuthState({});
  (api.listWorkspaces as jest.Mock).mockResolvedValue([{ id: 'ws-1' }]);
});

describe('workspace invitation — public link', () => {
  it('offers signup with the invitation token to an anonymous invitee', () => {
    render(<WorkspaceInvitePage />);

    const cta = screen.getByRole('link', { name: /Create account to join/i });
    // The token must survive the hand-off to signup, otherwise the invitee
    // lands on a normal signup and silently gets a personal tenant.
    expect(cta.getAttribute('href')).toBe(`/signup?invitation_token=${TOKEN}`);
    expect(screen.getByRole('link', { name: /Sign in to accept/i })).toBeTruthy();
  });

  it('accepts an invitation for a signed-in account and routes to the workspace', async () => {
    setAuthState({ isAuthenticated: true });
    (workspaceApi.acceptInvitation as jest.Mock).mockResolvedValue({
      status: 'accepted',
      workspace_id: 'ws-9',
      tenant_id: 'tenant-9',
      role: 'member',
    });

    render(<WorkspaceInvitePage />);
    fireEvent.click(screen.getByRole('button', { name: /Accept Invitation/i }));

    await waitFor(() => expect(workspaceApi.acceptInvitation).toHaveBeenCalledWith(TOKEN));
    await waitFor(() => expect(mockRouterPush).toHaveBeenCalledWith('/workspace/ws-9'));
  });

  it('reports an invalid invitation instead of pretending it worked', async () => {
    setAuthState({ isAuthenticated: true });
    (workspaceApi.acceptInvitation as jest.Mock).mockRejectedValue(
      new (require('@/lib/api-client').ApiError)(400, 'Invitation is invalid'),
    );

    render(<WorkspaceInvitePage />);
    fireEvent.click(screen.getByRole('button', { name: /Accept Invitation/i }));

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toMatch(/invalid, expired, or has already been used/i);
    expect(mockRouterPush).not.toHaveBeenCalled();
  });
});

describe('workspace invitation — signup consumes the token', () => {
  it('forwards the invitation token to the signup call', async () => {
    const signup = jest.fn().mockResolvedValue(undefined);
    setAuthState({ signup });

    render(<SignupPage />);
    expect(screen.getByText('You have been invited')).toBeTruthy();

    fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Invitee User' } });
    fireEvent.change(screen.getByLabelText('Email'), {
      target: { value: 'invitee@vaeloom.test' },
    });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'Passw0rd-2026' } });
    fireEvent.change(screen.getByLabelText('Confirm password'), {
      target: { value: 'Passw0rd-2026' },
    });
    fireEvent.click(screen.getByLabelText(/Terms of Service/i));
    fireEvent.click(screen.getByRole('button', { name: /Create account/i }));

    await waitFor(() =>
      expect(signup).toHaveBeenCalledWith(
        'invitee@vaeloom.test',
        'Passw0rd-2026',
        'Invitee User',
        true,
        TOKEN,
      ),
    );
  });
});
