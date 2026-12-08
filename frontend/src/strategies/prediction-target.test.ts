import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import { getDraft, getReleases } from './api';
import { draftFixture, releaseFixture } from './strategy.test-support';
import { defaultPredictionTarget, isPredictionTarget } from './prediction-target';

afterEach(() => vi.unstubAllGlobals());
describe('optional frozen prediction targets', () => {
  it('accepts absent and null targets without adding configuration to historical versions', async () => {
    for (const target of [undefined, null]) {
      const draft = draftFixture();
      if (target === null) draft.config.prediction_target = null;
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(draft)));
      expect((await getDraft(draft.id)).config).toEqual(draft.config);
      const release = releaseFixture(draft);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items: [release] })));
      expect((await getReleases(draft.id)).items[0].config).toEqual(release.config);
    }
  });
  it('preserves decimal strings and accepts inclusive domain endpoints', async () => {
    const draft = draftFixture();
    draft.config.prediction_target = {
      ...defaultPredictionTarget(),
      up_threshold: '0.0100',
      down_threshold: '-0.0100',
    };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(draft)));
    expect((await getDraft(draft.id)).config.prediction_target).toEqual(
      draft.config.prediction_target,
    );
    for (const horizon_sessions of [1, 60])
      expect(
        isPredictionTarget({
          ...defaultPredictionTarget(),
          horizon_sessions,
          up_threshold: '1',
          down_threshold: '-1',
        }),
      ).toBe(true);
  });
  it('rejects ambiguous clocks, non-decimal ratios and invalid target bounds', () => {
    const invalid = [
      ...[0, 61, 1.5, '5', true].map((horizon_sessions) => ({ horizon_sessions })),
      ...[0.01, true, '', ' ', '1e-2', 'NaN', '0', '-0.01', '1.01', '0.12345678901'].map(
        (up_threshold) => ({ up_threshold }),
      ),
      ...[-0.01, '0.01', '0', '-1.01', '-0.12345678901'].map((down_threshold) => ({
        down_threshold,
      })),
      { kind: 'price_path' },
      { return_basis: 'total_return' },
      { price_basis: 'adjusted' },
    ];
    for (const fields of invalid)
      expect(isPredictionTarget({ ...defaultPredictionTarget(), ...fields })).toBe(false);
  });
});
