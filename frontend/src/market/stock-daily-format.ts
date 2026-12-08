import { stockDailyDecimal } from './stock-daily-api';

const scale = 10_000_000_000n;
const units = (value: string) => {
  if (!stockDailyDecimal(value)) throw new Error('INVALID_STOCK_PRICE');
  const [whole, fraction = ''] = value.split('.');
  return BigInt(whole) * scale + BigInt(fraction.padEnd(10, '0'));
};
const decimal = (value: bigint) => {
  const negative = value < 0n,
    absolute = negative ? -value : value;
  const fraction = (absolute % scale).toString().padStart(10, '0').replace(/0+$/, '');
  return `${negative ? '-' : ''}${absolute / scale}${fraction ? `.${fraction}` : ''}`;
};
/** Source preclose comparison only, not a holding or total return. */
export function stockDailyChange(close: string, preclose: string) {
  const current = units(close),
    prior = units(preclose);
  if (current <= 0n || prior <= 0n) throw new Error('INVALID_STOCK_PRICE');
  const delta = current - prior,
    absolute = delta < 0n ? -delta : delta;
  const numerator = absolute * 10_000n;
  let hundredths = numerator / prior;
  if ((numerator % prior) * 2n >= prior) hundredths++;
  const prefix = delta > 0n ? '+' : delta < 0n ? '-' : '';
  return {
    delta: `${delta > 0n ? '+' : ''}${decimal(delta)}`,
    percent: `${hundredths === 0n ? '' : prefix}${hundredths / 100n}.${(hundredths % 100n).toString().padStart(2, '0')}%`,
    direction: delta > 0n ? 'up' : delta < 0n ? 'down' : 'flat',
  } as const;
}
