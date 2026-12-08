import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Release } from './api';
import {
  getFocusedRelease,
  parseFocusedRelease,
  ReleaseFocusError,
  type ReleaseFocusTarget,
} from './release-focus-api';
import { draftFixture, releaseFixture } from './strategy.test-support';

const target: ReleaseFocusTarget = {
  releaseId: '10000000-0000-4000-8000-000000000001',
  instrumentId: 'TEST:focus_a',
  scope: 'fixture',
};
function value(): Release {
  const release = releaseFixture(draftFixture());
  release.config.instrument_ids = [target.instrumentId];
  release.strategy_version_id = `strategy:${release.draft_id}:v${release.version}`;
  return release;
}
afterEach(() => vi.unstubAllGlobals());
describe('private exact-release validation', () => {
  it('accepts the real producer version identity without recomputing configuration or code hashes', () => {
    expect(parseFocusedRelease(value(), target)).toEqual(value());
  });
  it.each(['1E-2', '0.0100000000', '5e-1', '0E+2', '-0.00', '  +.01  ', '1_0e-3'])(
    'accepts the registered Decimal threshold syntax %s without normalizing the sealed configuration',
    (threshold) => {
      const release = value();
      release.config.algorithm_id = 'price-momentum';
      release.config.parameters = { lookback: 20, threshold_ratio: threshold };
      release.config.minimum_history = 21;
      expect(parseFocusedRelease(release, target).config.parameters.threshold_ratio).toBe(
        threshold,
      );
    },
  );
  it.each(['0.5000000001', '1e-11', '-0.01', 'NaN', 'Infinity', '0x0', '0.01private'])(
    'rejects an invalid registered threshold %s',
    (threshold) => {
      const release = value();
      release.config.algorithm_id = 'price-momentum';
      release.config.parameters = { lookback: 20, threshold_ratio: threshold };
      release.config.minimum_history = 21;
      expect(() => parseFocusedRelease(release, target)).toThrow(ReleaseFocusError);
    },
  );
  it('compares publication and current metadata clocks with exact microseconds, including equal instants', () => {
    const release = value();
    release.published_at = '2026-09-16T11:00:00.000001Z';
    release.instance.updated_at = '2026-09-16T11:00:00.000001+00:00';
    release.lifecycle.updated_at = release.published_at;
    expect(parseFocusedRelease(release, target)).toBe(release);
    release.instance.updated_at = '2026-09-16T11:00:00.000000Z';
    expect(() => parseFocusedRelease(release, target)).toThrow(ReleaseFocusError);
  });
  it.each([
    (r: Release) => {
      r.version = Number.MAX_SAFE_INTEGER + 1;
    },
    (r: Release) => {
      r.draft_revision = 0;
    },
    (r: Release) => {
      r.instance.revision = 0;
    },
    (r: Release) => {
      r.lifecycle.revision = 1.5;
    },
    (r: Release) => {
      r.code_hash = 'a'.repeat(63);
    },
    (r: Release) => {
      r.draft_id = 'PRIVATE_UUID';
    },
    (r: Release) => {
      r.config.minimum_history = 19;
    },
    (r: Release) => {
      r.config.timing.delay_minutes = 180;
      r.config.timing.deadline_minutes = 180;
    },
    (r: Release) => {
      r.config.timing.max_data_delay_sessions = -1;
    },
    (r: Release) => {
      r.config.risk.max_position_weight = '0.9000000001';
    },
    (r: Release) => {
      r.config.parameters.unregistered = 10;
    },
  ])('rejects incoherent frozen metadata or rules #%#', (mutate) => {
    const release = value();
    mutate(release);
    expect(() => parseFocusedRelease(release, target)).toThrow(ReleaseFocusError);
  });
  it('uses the exact existing GET and static errors instead of exposing driver response text', async () => {
    const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      expect(String(input)).toBe(`/api/v1/strategies/releases/${target.releaseId}`);
      expect(init?.method).toBe('GET');
      return Promise.resolve(
        new Response(JSON.stringify({ detail: { code: 'PRIVATE_DRIVER_SECRET' } }), {
          status: 503,
        }),
      );
    });
    vi.stubGlobal('fetch', fetch);
    await expect(getFocusedRelease(target)).rejects.toMatchObject({
      status: 503,
      code: 'UNAVAILABLE',
      message: 'UNAVAILABLE',
    });
    expect(fetch.mock.calls[0][0]).toBe(`/api/v1/strategies/releases/${target.releaseId}`);
  });
  it('does not fetch an invalid target or a read already aborted', async () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(getFocusedRelease({ ...target, scope: 'real' })).rejects.toMatchObject({
      code: 'INVALID_TARGET',
    });
    const request = new AbortController();
    request.abort();
    await expect(getFocusedRelease(target, request.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetch).not.toHaveBeenCalled();
  });
  it.each([200, 403])(
    'does not accept or report a cancelled response with HTTP %s after JSON decoding',
    async (status) => {
      const request = new AbortController();
      const response = new Response('{}', { status });
      vi.spyOn(response, 'json').mockImplementation(async () => {
        request.abort();
        return value();
      });
      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.resolve(response)),
      );
      await expect(getFocusedRelease(target, request.signal)).rejects.toMatchObject({
        name: 'AbortError',
      });
    },
  );
});
