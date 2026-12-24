import type { UUID, ISO8601, Email } from './domain';
import type { Workspace } from './workspace';

/**
 * Wire contracts shared between apps/web and apps/backend for the auth scaffold (file 01).
 * The backend implements these with Pydantic models; the web imports them for typed calls.
 * Keeping them here satisfies the acceptance criterion: no type duplication between web and backend.
 */

/** Public (safe) representation of a user — never includes the password hash. */
export interface PublicUser {
  id: UUID;
  email: Email;
  displayName: string;
  avatarUrl?: string | null;
  authProvider: string;
  emailVerified?: boolean;
  /** True when the user has completed TOTP enrolment. Server-authoritative. */
  mfaEnabled?: boolean;
  createdAt: ISO8601;
}

export interface SignupRequest {
  email: Email;
  password: string;
  displayName?: string;
  termsAccepted?: boolean;
  /**
   * Workspace invitation token.
   *
   * When present the account joins the inviting tenant instead of creating a
   * personal one, and the invitation is consumed as part of the signup. The
   * server is the only authority on whether the token is valid.
   */
  invitationToken?: string;
}

export interface LoginRequest {
  email: Email;
  password: string;
}

/** Returned by both signup and login: the session token plus the authenticated user. */
export interface AuthResponse {
  accessToken: string;
  refreshToken?: string;
  tokenType: 'Bearer';
  expiresIn: number;
  user: PublicUser;
}

export interface CreateWorkspaceRequest {
  name?: string;
}

/** JWT payload signed by the api and verified by the JwtStrategy. */
export interface JwtPayload {
  sub: UUID;
  email: Email;
}

/** Server-attested feature capabilities (E6). Gates navigation/enterprise pages. */
export interface MeCapabilities {
  /** True when the user's tenant is entitled to enterprise features. */
  enterprise: boolean;
}

export interface MeResponse {
  user: PublicUser;
  workspaces: Workspace[];
  /** Optional for compatibility with backends that predate the capabilities payload. */
  capabilities?: MeCapabilities;
  /**
   * True when the account has an unfinished onboarding enrollment.
   * Accounts that predate onboarding have no enrollment row and report false,
   * so they are never forced back through first-run setup.
   */
  onboardingRequired?: boolean;
  /** True when onboarding is finished, or when the account predates it. */
  onboardingCompleted?: boolean;
}
