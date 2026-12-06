/**
 * SDK wire types.
 *
 * Every alias here is derived from `specs/api/openapi.yaml` through
 * `pnpm gen:sdk-types`. Field names are snake_case because that is what the API
 * serialises; `transformKeys` in the Next.js web client is a local convenience
 * and is not applied to third-party callers.
 */
import type { components } from './generated/openapi';

export type { components, operations, paths } from './generated/openapi';

type Schemas = components['schemas'];

/** A memory as returned by `POST/GET /api/v1/memories`. */
export type Memory = Schemas['MemoryResponse'];

/** Request body for `POST /api/v1/memories`. */
export type MemoryCreateRequest = Schemas['MemoryCreate'];

/** Request body for `POST /api/v1/memories/search`. */
export type MemorySearchRequest = Schemas['MemorySearch'];

/** One hit from `POST /api/v1/memories/search`. */
export type MemorySearchResult = Schemas['MemorySearchResult'];

/** An agent as returned by `GET /api/v1/agents/{agent_id}`. */
export type Agent = Schemas['AgentResponse'];

/** Request body for `POST /api/v1/agents/{agent_id}/execute`. */
export type AgentExecuteRequest = Schemas['AgentExecute'];

/** An execution as returned by the agent execute/run endpoints. */
export type AgentExecution = Schemas['api__schemas__agent__ExecutionResponse'];

/**
 * `GET /api/v1/agents` returns an untyped dict, so this page shape is written
 * by hand from the router's return value rather than derived from the spec.
 */
export interface AgentListResponse {
  agents: Agent[];
  total: number;
  page: number;
  page_size: number;
}

export interface ListAgentsParams {
  page?: number;
  page_size?: number;
  category?: string;
  search?: string;
}

export interface HealthResponse {
  status: string;
  [key: string]: unknown;
}

/**
 * The product error envelope (A0.2). SCIM endpoints use RFC 7644 instead and
 * are not represented here.
 */
export interface ApiErrorDetail {
  code: string;
  message: string;
  details?: unknown;
  request_id?: string;
  docs_url?: string;
}

export interface ApiErrorBody {
  error?: ApiErrorDetail;
  status?: number;
  title?: string;
  type?: string;
  instance?: string;
  /** Legacy compatibility field retained by the API. */
  detail?: string;
}

/** @deprecated Use `MemorySearchRequest`; `filters`/`limit` were never sent. */
export type MemoryQuery = MemorySearchRequest;
