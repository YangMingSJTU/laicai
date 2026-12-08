import { describe, expect, it } from 'vitest';
import { decimalText } from '../execution/account-format';
import { stockRatioPercent } from './stock-financial-format';

describe('source average ROE fraction to percent', () => {
  it.each([
    ['0.074617', '7.4617'],
    ['0.179543', '17.9543'],
    ['-0.179543', '-17.9543'],
    ['0', '0'],
    ['-0.000000000001', '-0.0000000001'],
    ['1.25', '125'],
    ['99999999999999999999.123456', '9999999999999999999912.3456'],
  ])('preserves exact source digits for %s', (raw, percent) => {
    expect(stockRatioPercent(raw)).toBe(percent);
  });
  it('uses the existing display rounding only after the exact scale conversion', () => {
    expect(decimalText(stockRatioPercent('0.074617'), 2)).toBe('7.46');
    expect(decimalText(stockRatioPercent('-0.074617'), 2)).toBe('-7.46');
  });
});
