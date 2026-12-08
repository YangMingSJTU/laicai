import { describe, expect, it } from 'vitest';
import { backtestDay, backtestTime } from './backtest-format';

describe('explicit UTC backtest presentation', () => {
  it('converts positive offsets before labelling or slicing the date', () => {
    expect(backtestTime('2026-09-16T00:30:00+08:00')).toBe('2026-09-15 16:30 UTC');
    expect(backtestDay('2026-09-16T00:30:00+08:00')).toBe('2026-09-15');
  });
  it('converts negative offsets across midnight consistently', () => {
    expect(backtestTime('2026-09-15T23:30:00-04:00')).toBe('2026-09-16 03:30 UTC');
    expect(backtestDay('2026-09-15T23:30:00-04:00')).toBe('2026-09-16');
  });
});
