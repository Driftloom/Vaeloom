import type { AxiosInstance, AxiosRequestConfig } from 'axios';
import axios from 'axios';

import type {
  Agent,
  AgentExecution,
  AgentListResponse,
  ApiErrorBody,
  HealthResponse,
  ListAgentsParams,
  Memory,
  MemoryCreateRequest,
  MemorySearchRequest,
  MemorySearchResult,
} from './types';

export interface VaeloomClientConfig {
  apiKey?: string;
  accessToken?: string;
  baseUrl?: string;
  /**
   * Advisory only. The API resolves the tenant from the authenticated
   * credential; a mismatching header is logged and ignored.
   */
  tenantId?: string;
}

/** An HTTP failure carrying the server's A0.2 error envelope. */
export class VaeloomApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly requestId?: string,
    readonly docsUrl?: string,
    readonly body?: unknown,
  ) {
    super(message);
    this.name = 'VaeloomApiError';
  }
}

export class VaeloomClient {
  private client: AxiosInstance;
  private config: Required<VaeloomClientConfig>;

  constructor(config: VaeloomClientConfig = {}) {
    this.config = {
      apiKey: config.apiKey || '',
      accessToken: config.accessToken || '',
      baseUrl: config.baseUrl || 'https://api.vaeloom.dev',
      tenantId: config.tenantId || '',
    };

    this.client = axios.create({
      baseURL: this.config.baseUrl,
      headers: this.buildHeaders(),
      timeout: 30000,
    });

    this.client.interceptors.response.use(
      (response) => response,
      (error) => {
        if (!error.response) throw error;
        const body = error.response.data as ApiErrorBody | undefined;
        const detail = body?.error;
        throw new VaeloomApiError(
          error.response.status,
          detail?.code ?? `http_${error.response.status}`,
          detail?.message ?? `Request failed with status ${error.response.status}`,
          detail?.request_id,
          detail?.docs_url,
          body,
        );
      },
    );
  }

  private buildHeaders(): Record<string, string> {
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
    };
    if (this.config.apiKey) headers['X-API-Key'] = this.config.apiKey;
    if (this.config.accessToken) headers['Authorization'] = `Bearer ${this.config.accessToken}`;
    if (this.config.tenantId) headers['X-Tenant-ID'] = this.config.tenantId;
    return headers;
  }

  // Memory
  async createMemory(data: MemoryCreateRequest): Promise<Memory> {
    const { data: memory } = await this.client.post<Memory>('/api/v1/memories', data);
    return memory;
  }

  async getMemory(id: string): Promise<Memory> {
    const { data: memory } = await this.client.get<Memory>(`/api/v1/memories/${id}`);
    return memory;
  }

  /**
   * Semantic search. Returns a bare array of `{ memory, score }` hits — the
   * endpoint has no pagination envelope. Use `top_k` and `threshold`, not the
   * old `limit`/`minScore` names, which the API never read.
   */
  async searchMemories(query: MemorySearchRequest): Promise<MemorySearchResult[]> {
    const { data: hits } = await this.client.post<MemorySearchResult[]>(
      '/api/v1/memories/search',
      query,
    );
    return hits;
  }

  async deleteMemory(id: string): Promise<void> {
    await this.client.delete(`/api/v1/memories/${id}`);
  }

  // Agents
  async listAgents(params: ListAgentsParams = {}): Promise<AgentListResponse> {
    const { data: page } = await this.client.get<AgentListResponse>('/api/v1/agents', { params });
    return page;
  }

  async executeAgent(agentId: string, input: Record<string, unknown>): Promise<AgentExecution> {
    const { data: execution } = await this.client.post<AgentExecution>(
      `/api/v1/agents/${agentId}/execute`,
      { input },
    );
    return execution;
  }

  async getAgentStatus(agentId: string): Promise<Agent> {
    const { data: agent } = await this.client.get<Agent>(`/api/v1/agents/${agentId}`);
    return agent;
  }

  // Health
  async healthCheck(): Promise<string> {
    const { data } = await this.client.get<HealthResponse>('/health');
    return data.status;
  }

  // Raw request
  async request<T>(config: AxiosRequestConfig): Promise<T> {
    const { data } = await this.client.request<T>(config);
    return data;
  }
}
