import { describe, expect, it } from 'vitest';
import {
  ASSETS,
  AS_OF,
  barsForRange,
  makeObservations,
  movingAverage,
  fixtureQuery,
  readSession,
} from './fixtures';

describe('versioned demonstration fixtures', () => {
  it('uses deterministic closing prices and ends at the displayed quote', () => {
    expect(ASSETS['demo-stock'].bars.at(-1)).toEqual({ date: AS_OF, close: 42.6 });
    expect(ASSETS['demo-etf'].bars.at(-1)).toEqual({ date: AS_OF, close: 4.26 });
    expect(barsForRange(ASSETS['demo-stock'], '3m')).toHaveLength(66);
  });
  it('calculates averages without filling insufficient windows with zero', () => {
    const bars = [1, 2, 3, 4, 5].map((close) => ({ date: 'demo', close }));
    expect(movingAverage(bars, 3)).toEqual([null, null, 2, 3, 4]);
  });
  it('never invents observations for empty or insufficient samples', () => {
    expect(makeObservations(ASSETS['demo-stock'], 'empty')).toEqual([]);
    expect(makeObservations(ASSETS['demo-stock'], 'insufficient')).toEqual([]);
  });
  it('uses only twelve same-source bars for insufficient samples, never a full MA20', () => {
    for (const asset of Object.values(ASSETS)) {
      for (const range of ['3m', '1y', 'all'] as const) {
        const bars = barsForRange(asset, range, 'insufficient');
        expect(bars).toEqual(asset.bars.slice(-12));
        expect(bars.at(-1)?.close).toBe(Number(asset.price));
        expect(movingAverage(bars, 20)).toEqual(Array(12).fill(null));
        expect(movingAverage(bars, 5).at(-1)).not.toBeNull();
      }
    }
  });
  it('keeps a stale observation and its actual input date aligned', () => {
    const normal = makeObservations(ASSETS['demo-stock'], 'normal');
    const stale = makeObservations(ASSETS['demo-stock'], 'stale');
    expect(stale[0]).toEqual(normal[1]);
    expect(stale[0].date).toBe('2026-09-14');
    expect(stale.some((row) => row.date === AS_OF)).toBe(false);
  });
  it('does not reuse company metrics on the ETF', () => {
    expect(ASSETS['demo-etf'].metrics.map((metric) => metric.label)).not.toContain('市盈率 TTM');
    expect(
      ASSETS['demo-etf'].metrics.find((metric) => metric.label === '近 12 月现金分配率')?.value,
    ).toBe('—');
  });
  it('cancels a late fixture request', async () => {
    const abort = new AbortController();
    const request = fixtureQuery('old instrument', abort.signal);
    abort.abort();
    await expect(request).rejects.toMatchObject({ name: 'AbortError' });
  });
  it('survives malformed session JSON', () => {
    sessionStorage.setItem('broken', '{');
    expect(readSession('broken', 'default')).toBe('default');
  });
});
