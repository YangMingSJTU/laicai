import { describe, expect, it } from 'vitest';
import { stockDailyChange } from './stock-daily-format';

describe('exact source preclose comparison, never a holding return', () => {
  it.each([
    ['1330', '1320', '+10', '+0.76%', 'up'],
    ['1310', '1320', '-10', '-0.76%', 'down'],
    ['1320', '1320', '0', '0.00%', 'flat'],
    ['20001', '20000', '+1', '+0.01%', 'up'],
    ['19999', '20000', '-1', '-0.01%', 'down'],
    ['20001', '20001.0000000001', '-0.0000000001', '0.00%', 'down'],
    [
      '999999999999999999.9999999999',
      '999999999999999999.9999999998',
      '+0.0000000001',
      '0.00%',
      'up',
    ],
    ['1.0000000001', '0.0000000001', '+1', '+1000000000000.00%', 'up'],
    ['0.99995', '1', '-0.00005', '-0.01%', 'down'],
    ['1.00005', '1', '+0.00005', '+0.01%', 'up'],
    ['1.0000499999', '1', '+0.0000499999', '0.00%', 'up'],
  ])('preserves %s versus %s exactly', (close, preclose, delta, percent, direction) => {
    expect(stockDailyChange(close, preclose)).toEqual({ delta, percent, direction });
  });
  it.each(['0', '-1', '1e2', '01', '1.00000000001', '1000000000000000000', '1\n'])(
    'rejects invalid/zero price %s',
    (value) => {
      expect(() => stockDailyChange(value, '1')).toThrow('INVALID_STOCK_PRICE');
      expect(() => stockDailyChange('1', value)).toThrow('INVALID_STOCK_PRICE');
    },
  );
});
