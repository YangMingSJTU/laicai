import { describe, expect, it } from 'vitest';
import { draftStartingConfig } from './draft-starting-point';
import { configFixture } from './strategy.test-support';

describe('draft starting configuration', () => {
  it.each(['dual-ma', 'price-momentum'] as const)(
    'preserves all registered %s defaults in the ordinary starting point',
    (algorithm) => {
      const defaults = configFixture(algorithm);
      const result = draftStartingConfig(defaults, 'template');
      expect(result).toEqual(defaults);
      expect(result).not.toBe(defaults);
      expect(result?.timing).not.toBe(defaults.timing);
      expect(result?.parameters).not.toBe(defaults.parameters);
    },
  );

  it('adapts only two explicit fields without mutating or retaining the server configuration', () => {
    const defaults = configFixture('price-momentum');
    defaults.instrument_ids = ['TEST:original'];
    defaults.timing.delay_minutes = 45;
    defaults.timing.deadline_minutes = 300;
    defaults.timing.max_data_delay_sessions = 2;
    defaults.parameters = { lookback: 31, threshold_ratio: '0.03' };
    defaults.minimum_history = 32;
    defaults.risk = { max_position_weight: '0.7', min_cash_weight: '0.3' };
    defaults.note = '服务端登记说明';
    const original = structuredClone(defaults);
    const result = draftStartingConfig(defaults, 'reviewed-history');
    expect(result).toEqual({
      ...original,
      instrument_ids: ['XSHG:510300'],
      timing: { ...original.timing, delay_minutes: 180 },
    });
    expect(defaults).toEqual(original);
    result!.parameters.lookback = 40;
    result!.risk.max_position_weight = '0.6';
    result!.timing.deadline_minutes = 320;
    result!.instrument_ids[0] = 'TEST:edited';
    expect(defaults).toEqual(original);
  });

  it.each([60, 120, 180])('refuses an incompatible %i deadline without changing it', (deadline) => {
    const defaults = configFixture();
    defaults.timing.deadline_minutes = deadline;
    const original = structuredClone(defaults);
    expect(draftStartingConfig(defaults, 'reviewed-history')).toBeNull();
    expect(defaults).toEqual(original);
    expect(draftStartingConfig(defaults, 'template')).toEqual(original);
  });
});
