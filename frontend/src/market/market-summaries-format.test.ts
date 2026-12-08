import { describe, expect, it } from 'vitest';
import {
  formatSummaryDecimal,
  formatSummaryPercent,
  marketSummaryChange,
  summaryComparison,
  summaryPrice,
} from './market-summaries-format';

describe('exact list price comparisons, not total returns', () => {
  it.each([
    ['1330', '1320', '10', '0.76', 'up'],
    ['1310', '1320', '-10', '-0.76', 'down'],
    ['1320', '1320', '0', '0.00', 'flat'],
    ['1.00005', '1', '0.00005', '0.01', 'up'],
    ['0.99995', '1', '-0.00005', '-0.01', 'down'],
    ['1.0000499999', '1', '0.0000499999', '0.00', 'up'],
    ['0.9999500001', '1', '-0.0000499999', '0.00', 'down'],
    ['1.0000000001', '1', '0.0000000001', '0.00', 'up'],
    ['0.9999999999', '1', '-0.0000000001', '0.00', 'down'],
    [
      '999999999999999999.9999999999',
      '999999999999999999.9999999998',
      '0.0000000001',
      '0.00',
      'up',
    ],
    [
      '999999999999999999.9999999999',
      '0.0000000001',
      '999999999999999999.9999999998',
      '999999999999999999999999999800.00',
      'up',
    ],
  ])(
    '%s versus %s preserves unrounded direction',
    (price, reference, change, percent, direction) => {
      expect(marketSummaryChange(price, reference)).toEqual({
        change,
        change_percent: percent,
        direction,
      });
    },
  );
  it.each(['0', '-1', '01', '1.0', '1e2', '1\n', ' 1', '1.00000000001', '1000000000000000000'])(
    'rejects a noncanonical price %j',
    (value) => {
      expect(() => marketSummaryChange(value, '1')).toThrow('INVALID_SUMMARY_PRICE');
      expect(() => marketSummaryChange('1', value)).toThrow('INVALID_SUMMARY_PRICE');
    },
  );
  it.each([
    ['1330', '1,330.00'],
    ['4.2', '4.20'],
    ['0.0000000001', '0.0000000001'],
    ['999999999999999999.1234567891', '999,999,999,999,999,999.1234567891'],
  ])('formats price %s without dropping source precision', (value, expected) => {
    expect(summaryPrice(value)).toBe(expected);
  });
  it('keeps very small nonzero movements distinct from truly flat values', () => {
    expect(summaryComparison(marketSummaryChange('1.0000000001', '1'))).toEqual({
      delta: '+0.0000000001',
      percent: '0.00%',
      direction: 'up',
    });
    expect(summaryComparison(marketSummaryChange('0.9999999999', '1'))).toEqual({
      delta: '-0.0000000001',
      percent: '0.00%',
      direction: 'down',
    });
    expect(summaryComparison(marketSummaryChange('1', '1'))).toEqual({
      delta: '0',
      percent: '0.00%',
      direction: 'flat',
    });
    expect(summaryComparison(marketSummaryChange('1330', '1320')).percent).toBe('+0.76%');
  });
  it('groups full delta and extreme percentage strings without Number', () => {
    expect(formatSummaryDecimal('-123456789.0000000001')).toBe('-123,456,789.0000000001');
    expect(formatSummaryPercent('999999999999999999999999999800.00', true)).toBe(
      '+999,999,999,999,999,999,999,999,999,800.00%',
    );
    expect(() => formatSummaryDecimal('-0')).toThrow();
    expect(() => formatSummaryPercent('-0.00')).toThrow();
    expect(() => formatSummaryPercent('1.00\n')).toThrow();
    expect(() => formatSummaryPercent('1e2')).toThrow();
  });
});
