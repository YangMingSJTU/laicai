import { expect, it } from 'vitest';
import { monitorPriceChange } from './monitor-format';

it('uses exact decimal changes, HALF_UP percentage rounding and preserves tiny movement direction', () => {
  expect(monitorPriceChange('1.00005000', '1.00000000')).toEqual({
    direction: 'up',
    delta: '+0.00005',
    percent: '+0.01%',
  });
  expect(monitorPriceChange('999999999999.99999998', '999999999999.99999999')).toEqual({
    direction: 'down',
    delta: '-0.00000001',
    percent: '微跌 <0.01%',
  });
  expect(monitorPriceChange('1.00000001', '1')).toEqual({
    direction: 'up',
    delta: '+0.00000001',
    percent: '微涨 <0.01%',
  });
  expect(monitorPriceChange('4.000', '4.0')).toEqual({
    direction: 'flat',
    delta: '0',
    percent: '0.00%',
  });
});
