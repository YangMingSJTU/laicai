import { QueryClient } from '@tanstack/react-query';
import { waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  admittedPreparationFixture,
  preparationResponse,
} from './dataset-preparation.test-support';
import {
  clearSettledDatasetCommand,
  hasUnconfirmedDatasetRegistration,
  retryDatasetRegistration,
  startDatasetRegistration,
} from './dataset-preparation-command';

const clients: QueryClient[] = [];
function client() {
  const value = new QueryClient();
  clients.push(value);
  return value;
}
afterEach(() => {
  clients.splice(0).forEach((cache) => cache.clear());
  vi.unstubAllGlobals();
});
describe('bounded resident registration commands', () => {
  it('retains only the minimal frozen owner and original tuple, independent of mutable caller objects', async () => {
    const f = admittedPreparationFixture(),
      cache = client();
    const fetch = vi.fn().mockResolvedValue(preparationResponse(f.registration));
    vi.stubGlobal('fetch', fetch);
    expect(startDatasetRegistration(cache, f.release, f.preview)).toBe(true);
    f.release.config.name = 'changed';
    f.release.config.instrument_ids[0] = 'TEST:CHANGED';
    f.preview.dataset_id = 'f'.repeat(64);
    await waitFor(() => expect(cache.getMutationCache().getAll()[0].state.status).toBe('success'));
    const variables = cache.getMutationCache().getAll()[0].state.variables as Record<
      string,
      unknown
    >;
    expect(variables.body).toEqual(f.request);
    expect(variables.owner).toEqual({
      id: f.request.release_id,
      config_hash: f.release.config_hash,
      code_hash: f.release.code_hash,
      config: { instrument_ids: ['XSHG:510300'], timing: { delay_minutes: 180 } },
    });
    expect(JSON.stringify(variables.owner)).not.toContain('changed');
  });
  it('refuses replacement or clearing of an unknown command, even for the same owner', async () => {
    const f = admittedPreparationFixture(),
      cache = client();
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('LOST')));
    startDatasetRegistration(cache, f.release, f.preview);
    await waitFor(() => expect(cache.getMutationCache().getAll()[0].state.status).toBe('error'));
    const first = cache.getMutationCache().getAll()[0];
    expect(hasUnconfirmedDatasetRegistration(cache)).toBe(true);
    expect(clearSettledDatasetCommand(cache, f.release)).toBe(false);
    expect(startDatasetRegistration(cache, f.release, f.preview)).toBe(false);
    expect(cache.getMutationCache().getAll()).toEqual([first]);
    expect(
      retryDatasetRegistration(cache, { ...f.release, id: '00000000-0000-4000-8000-000000000001' }),
    ).toBe(false);
  });
  it('does not invalidate another instrument or launch reads after registration', async () => {
    const f = admittedPreparationFixture(),
      cache = client();
    const key = ['historical-backtest', 'datasets', 'XSHG:510300'];
    cache.setQueryData(key, { items: [] });
    cache.setQueryData(['historical-backtest', 'datasets', 'TEST:OTHER'], { items: [] });
    const fetch = vi.fn().mockResolvedValue(preparationResponse(f.registration));
    vi.stubGlobal('fetch', fetch);
    startDatasetRegistration(cache, f.release, f.preview);
    await waitFor(() => expect(cache.getMutationCache().getAll()[0].state.status).toBe('success'));
    expect(cache.getQueryState(key)?.isInvalidated).toBe(true);
    expect(
      cache.getQueryState(['historical-backtest', 'datasets', 'TEST:OTHER'])?.isInvalidated,
    ).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it('bounds retained successful identities to 64 without local storage or invented requests', async () => {
    const f = admittedPreparationFixture(),
      cache = client();
    const fetch = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const request = JSON.parse(String(init?.body)) as { release_id: string };
      return preparationResponse({ ...f.registration, release_id: request.release_id });
    });
    vi.stubGlobal('fetch', fetch);
    for (let index = 0; index < 65; index++) {
      const id = '00000000-0000-4000-8000-' + index.toString().padStart(12, '0');
      const owner = { ...f.release, id },
        preview = { ...f.preview, release_id: id };
      expect(startDatasetRegistration(cache, owner, preview)).toBe(true);
      const command = cache.getMutationCache().getAll().at(-1)!;
      await new Promise<void>((resolve, reject) => {
        const changed = () => {
          if (command.state.status === 'success' || command.state.status === 'error') {
            unsubscribe();
            if (command.state.status === 'error') reject(command.state.error);
            else resolve();
          }
        };
        const unsubscribe = cache.getMutationCache().subscribe(changed);
        changed();
      });
    }
    expect(cache.getMutationCache().getAll()).toHaveLength(64);
    expect(fetch).toHaveBeenCalledTimes(65);
    expect(
      cache
        .getMutationCache()
        .getAll()
        .every((mutation) => mutation.options.gcTime === Infinity),
    ).toBe(true);
  });
});
