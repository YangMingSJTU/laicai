import { describe, expect, it } from 'vitest';
import { parseStockProfile, STOCK_PROFILE_ID } from './stock-profile-api';
import { parseStockProfileRefresh } from './stock-profile-refresh-api';
import { stockProfileRefreshFixture } from './stock-profile-refresh.test-support';
import { stockProfileFixture, stockUnavailable } from './stock-profile.test-support';

describe('current EPS and average ROE source boundary', () => {
  it.each(['65.142936', '-2.125', '0', '0.000000000001', '1.25'])(
    'preserves signed, zero and small financial source values: %s',
    (value) => {
      const dto = stockProfileFixture();
      dto.profile.financials.eps_ttm.value = value;
      dto.profile.financials.roe_average.value = value;
      expect(parseStockProfile(dto, STOCK_PROFILE_ID)).toBe(dto);
    },
  );
  it('binds the empty response and the operational epoch to current v3 without prior facts', () => {
    const dto = stockUnavailable();
    expect(parseStockProfile(dto, STOCK_PROFILE_ID)).toBe(dto);
    expect(dto.current_source_contract).toBe('stock-profile/v3');
    const status = stockProfileRefreshFixture('not_recorded');
    expect(parseStockProfileRefresh(status, STOCK_PROFILE_ID)).toBe(status);
    expect(status.source_contract).toBe('stock-profile/v3');
  });
  it.each(['eps_ttm', 'roe_average'] as const)(
    'keeps a missing %s distinct from zero while preserving other financial values',
    (field) => {
      const dto = stockProfileFixture();
      dto.profile.financials[field] = { value: null, unknown_reason: 'not_reported' };
      expect(parseStockProfile(dto, STOCK_PROFILE_ID)).toBe(dto);
    },
  );
  it.each([
    [
      'EPS unit',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Object.assign(d.profile.financials, { eps_ttm_unit: 'yuan' }),
    ],
    [
      'ROE unit',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Object.assign(d.profile.financials, { roe_average_unit: 'percent' }),
    ],
    [
      'missing EPS',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Reflect.deleteProperty(d.profile.financials, 'eps_ttm'),
    ],
    [
      'missing ROE',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Reflect.deleteProperty(d.profile.financials, 'roe_average'),
    ],
    [
      'missing EPS unit',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Reflect.deleteProperty(d.profile.financials, 'eps_ttm_unit'),
    ],
    [
      'missing ROE unit',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Reflect.deleteProperty(d.profile.financials, 'roe_average_unit'),
    ],
    [
      'extra metric',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Object.assign(d.profile.financials, { weighted_roe: '0.18' }),
    ],
    [
      'no-row EPS with report',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Object.assign(d.profile.financials, {
          eps_ttm: { value: null, unknown_reason: 'no_rows' },
        }),
    ],
    [
      'missing value reason',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Object.assign(d.profile.financials, { roe_average: { value: null, unknown_reason: null } }),
    ],
    [
      'number instead of decimal',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Object.assign(d.profile.financials, { eps_ttm: { value: 65.1, unknown_reason: null } }),
    ],
    [
      'nonfinite',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Object.assign(d.profile.financials, {
          roe_average: { value: 'Infinity', unknown_reason: null },
        }),
    ],
    [
      'exponent',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Object.assign(d.profile.financials, { eps_ttm: { value: '1e-4', unknown_reason: null } }),
    ],
    [
      'invented denominator',
      (d: ReturnType<typeof stockProfileFixture>) =>
        Object.assign(d.profile.financials.eps_ttm, { shares: '123' }),
    ],
  ] as const)('rejects %s', (_, mutate) => {
    const dto = stockProfileFixture();
    mutate(dto);
    expect(() => parseStockProfile(dto, STOCK_PROFILE_ID)).toThrow('INVALID_RESPONSE');
  });
  it.each(['stock-profile/v1', 'stock-profile/v2'])(
    'rejects retired source %s at every current admission boundary',
    (contract) => {
      for (const empty of [false, true]) {
        const dto = empty ? stockUnavailable() : stockProfileFixture();
        Object.assign(dto, { current_source_contract: contract });
        expect(() => parseStockProfile(dto, STOCK_PROFILE_ID)).toThrow('INVALID_RESPONSE');
      }
      const dto = stockProfileFixture();
      Object.assign(dto.profile, { source_contract: contract });
      expect(() => parseStockProfile(dto, STOCK_PROFILE_ID)).toThrow('INVALID_RESPONSE');
      const status = stockProfileRefreshFixture();
      Object.assign(status, { source_contract: contract });
      expect(() => parseStockProfileRefresh(status, STOCK_PROFILE_ID)).toThrow('INVALID_RESPONSE');
    },
  );
  it.each(['stock-profile-read/v1', 'stock-profile-read/v2'])(
    'does not upgrade the old read contract %s',
    (contract) => {
      const dto = { ...stockProfileFixture(), contract };
      expect(() => parseStockProfile(dto, STOCK_PROFILE_ID)).toThrow('INVALID_RESPONSE');
    },
  );
  it('rejects an old operational contract even with a current source claim', () => {
    const status = { ...stockProfileRefreshFixture(), contract: 'stock-profile-refresh/v1' };
    expect(() => parseStockProfileRefresh(status, STOCK_PROFILE_ID)).toThrow('INVALID_RESPONSE');
  });
});
