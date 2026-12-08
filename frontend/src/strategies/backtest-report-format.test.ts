import { describe, expect, it } from 'vitest';
import { backtestNumeric, backtestPercent } from './backtest-report-format';

describe('exact fixed-report display rounding', () => {
  it.each([
    ['9007199254740993.01', 2, '9,007,199,254,740,993.01'],
    ['999999999999999999.995', 2, '1,000,000,000,000,000,000.00'],
    ['-999999999999999999.995', 2, '-1,000,000,000,000,000,000.00'],
    ['1.005', 2, '1.01'],
    ['-0.004', 2, '0.00'],
    ['1.23455', 4, '1.2346'],
    ['999999999999999999', 0, '999,999,999,999,999,999'],
  ] as const)('preserves decimal digits in %s', (value, digits, expected) => {
    expect(backtestNumeric(value, digits)).toBe(expected);
  });
  it.each([
    ['0.12005', '12.01%'],
    ['-0.12005', '-12.01%'],
    ['0.00001', '0.00%'],
    ['9999999999999999.0001', '999,999,999,999,999,900.01%'],
    ['0', '0.00%'],
    ['1', '100.00%'],
  ])('scales a ratio without binary arithmetic: %s', (value, expected) => {
    expect(backtestPercent(value)).toBe(expected);
  });
  it('keeps missing values distinct from a mathematical zero', () => {
    expect(backtestNumeric(null)).toBe('—');
    expect(backtestPercent(null)).toBe('—');
    expect(backtestNumeric('0')).toBe('0.00');
  });
});
