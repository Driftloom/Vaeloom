import axios from 'axios';

import { VaeloomApiError, VaeloomClient } from '../client';

jest.mock('axios');
const mockedAxios = axios as jest.Mocked<typeof axios>;

describe('VaeloomClient TypeScript SDK', () => {
  let mockAxiosInstance: any;

  beforeEach(() => {
    jest.clearAllMocks();
    mockAxiosInstance = {
      get: jest.fn(),
      post: jest.fn(),
      delete: jest.fn(),
      request: jest.fn(),
      interceptors: {
        response: {
          use: jest.fn(),
        },
      },
    };
    mockedAxios.create.mockReturnValue(mockAxiosInstance);
  });

  it('configures authentication headers correctly with API Key', () => {
    const client = new VaeloomClient({
      apiKey: 'vael_test_key_12345678901234567890',
      tenantId: 'tenant-uuid-1',
    });

    const headers = (client as any).buildHeaders();
    expect(headers['X-API-Key']).toBe('vael_test_key_12345678901234567890');
    expect(headers['X-Tenant-ID']).toBe('tenant-uuid-1');
  });

  it('configures Bearer token authorization header when accessToken is provided', () => {
    const client = new VaeloomClient({ accessToken: 'access-token-abc' });

    const headers = (client as any).buildHeaders();
    expect(headers['Authorization']).toBe('Bearer access-token-abc');
    expect(headers['X-API-Key']).toBeUndefined();
  });

  it('creates a memory and returns the snake_case response as-is', async () => {
    const client = new VaeloomClient({ apiKey: 'vael_test_key' });
    const memoryData = { type: 'note', title: 'Q4 notes' };
    const returnedMemory = {
      id: 'mem-1',
      type: 'note',
      status: 'active',
      title: 'Q4 notes',
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    };
    mockAxiosInstance.post.mockResolvedValueOnce({ data: returnedMemory });

    const result = await client.createMemory(memoryData);

    expect(mockAxiosInstance.post).toHaveBeenCalledWith('/api/v1/memories', memoryData);
    expect(result).toEqual(returnedMemory);
  });

  it('searches memories with the real top_k/threshold body and returns bare hits', async () => {
    const client = new VaeloomClient({ apiKey: 'vael_test_key' });
    const query = { query: 'test query', top_k: 10 };
    const hits = [
      {
        memory: {
          id: 'mem-1',
          type: 'note',
          status: 'active',
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
        },
        score: 0.92,
      },
    ];
    mockAxiosInstance.post.mockResolvedValueOnce({ data: hits });

    const result = await client.searchMemories(query);

    expect(mockAxiosInstance.post).toHaveBeenCalledWith('/api/v1/memories/search', query);
    expect(result).toEqual(hits);
    expect(Array.isArray(result)).toBe(true);
  });

  it('deletes memory using DELETE /api/v1/memories/:id', async () => {
    const client = new VaeloomClient({ apiKey: 'vael_test_key' });
    mockAxiosInstance.delete.mockResolvedValueOnce({ status: 204 });

    await client.deleteMemory('mem-1');

    expect(mockAxiosInstance.delete).toHaveBeenCalledWith('/api/v1/memories/mem-1');
  });

  it('lists agents and preserves the page envelope', async () => {
    const client = new VaeloomClient({ apiKey: 'vael_test_key' });
    const page = {
      agents: [{ id: 'agent-1', name: 'Summarizer', status: 'idle', version: '1.0.0' }],
      total: 1,
      page: 1,
      page_size: 20,
    };
    mockAxiosInstance.get.mockResolvedValueOnce({ data: page });

    const result = await client.listAgents({ page: 1, page_size: 20 });

    expect(mockAxiosInstance.get).toHaveBeenCalledWith('/api/v1/agents', {
      params: { page: 1, page_size: 20 },
    });
    expect(result).toEqual(page);
  });

  it('executes an agent with the input envelope', async () => {
    const client = new VaeloomClient({ apiKey: 'vael_test_key' });
    const execution = {
      id: 'exec-1',
      agent_id: 'agent-1',
      status: 'completed',
      created_at: '2026-01-01T00:00:00Z',
    };
    mockAxiosInstance.post.mockResolvedValueOnce({ data: execution });

    const result = await client.executeAgent('agent-1', { prompt: 'hello' });

    expect(mockAxiosInstance.post).toHaveBeenCalledWith('/api/v1/agents/agent-1/execute', {
      input: { prompt: 'hello' },
    });
    expect(result).toEqual(execution);
  });

  it('maps the server error envelope to VaeloomApiError', () => {
    new VaeloomClient({ apiKey: 'vael_test_key' });
    const onRejected = mockAxiosInstance.interceptors.response.use.mock.calls[0][1];
    const rejection = {
      response: {
        status: 403,
        data: {
          error: {
            code: 'feature_disabled',
            message: 'Upgrade required',
            request_id: 'req-1',
            docs_url: 'https://docs.vaeloom.dev/errors/feature_disabled',
          },
        },
      },
    };

    expect(() => onRejected(rejection)).toThrow(VaeloomApiError);
    try {
      onRejected(rejection);
    } catch (error) {
      expect(error).toMatchObject({
        status: 403,
        code: 'feature_disabled',
        message: 'Upgrade required',
        requestId: 'req-1',
        docsUrl: 'https://docs.vaeloom.dev/errors/feature_disabled',
      });
    }
  });

  it('passes network failures through unchanged', () => {
    new VaeloomClient({ apiKey: 'vael_test_key' });
    const onRejected = mockAxiosInstance.interceptors.response.use.mock.calls[0][1];
    const networkError = new Error('ECONNREFUSED');

    expect(() => onRejected(networkError)).toThrow(networkError);
  });
});
