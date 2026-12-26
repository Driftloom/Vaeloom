import { api } from '@/lib/api';
import { featureFlagsApi } from '@/lib/api-client';

describe('featureFlagsApi workspace scoping', () => {
  const workspaceId = 'ws-123/alpha';
  const encodedWs = encodeURIComponent(workspaceId);
  const flagId = 'flag/1';
  const encodedFlag = encodeURIComponent(flagId);

  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('passes encoded workspace_id and flagId on update', async () => {
    const spy = jest.spyOn(api, 'request').mockResolvedValue({} as never);
    const body = { rollout_percentage: 50, enabled: true };
    await featureFlagsApi.update(workspaceId, flagId, body);
    expect(spy).toHaveBeenCalledWith(
      `/feature-flags/${encodedFlag}?workspace_id=${encodedWs}`,
      expect.objectContaining({
        method: 'PUT',
        body: JSON.stringify(body),
      }),
    );
  });

  it('passes encoded workspace_id and flagId on toggle', async () => {
    const spy = jest.spyOn(api, 'request').mockResolvedValue({} as never);
    await featureFlagsApi.toggle(workspaceId, flagId);
    expect(spy).toHaveBeenCalledWith(
      `/feature-flags/${encodedFlag}/toggle?workspace_id=${encodedWs}`,
      expect.objectContaining({
        method: 'POST',
      }),
    );
  });

  it('passes encoded workspace_id and flagId on delete', async () => {
    const spy = jest.spyOn(api, 'request').mockResolvedValue(undefined as never);
    await featureFlagsApi.delete(workspaceId, flagId);
    expect(spy).toHaveBeenCalledWith(
      `/feature-flags/${encodedFlag}?workspace_id=${encodedWs}`,
      expect.objectContaining({
        method: 'DELETE',
      }),
    );
  });
});
