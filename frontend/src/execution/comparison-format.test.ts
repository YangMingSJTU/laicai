import { describe, expect, it } from 'vitest';
import { pointStamp, returnText } from './comparison-format';

describe('fixed comparison display', () => {
  it.each([
    [null, '—'],
    ['0', '0.00%'],
    ['0.123456', '+12.35%'],
    ['-0.1416', '-14.16%'],
    ['-0.0000001', '0.00%'],
    ['0.9999995', '+100.00%'],
    ['900719925474099.12345', '+90,071,992,547,409,912.35%'],
  ])('formats %s without binary financial rounding', (input, expected) => {
    expect(returnText(input)).toBe(expected);
  });
  it('distinguishes a percentage-point difference from a relative return', () => {
    expect(returnText('0.015', ' pp')).toBe('+1.50 pp');
  });
  it('keeps microsecond-distinct range endpoints readable', () => {
    expect(pointStamp('2026-09-22T07:00:00.000001Z')).toContain('07:00:00.000001 UTC');
    expect(pointStamp('2026-09-22T07:00:00.120000+00:00')).toContain('07:00:00.12 UTC');
    expect(pointStamp(null)).toBe('尚未确认');
  });
});
