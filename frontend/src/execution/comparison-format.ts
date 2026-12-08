import { decimalText, stamp } from './account-format';

/** Display-only decimal shift; financial returns are calculated by the fixed report. */
export function returnText(value: string | null, unit: '%' | ' pp' = '%'): string {
  if (value === null) return '—';
  const negative = value.startsWith('-');
  const [whole, fraction = ''] = (negative ? value.slice(1) : value).split('.');
  const padded = fraction.padEnd(2, '0');
  const integer = `${whole}${padded.slice(0, 2)}`.replace(/^0+(?=\d)/, '');
  const shifted = `${negative ? '-' : ''}${integer}.${padded.slice(2) || '0'}`;
  const display = decimalText(shifted, 2);
  return `${!negative && display !== '0.00' ? '+' : ''}${display}${unit}`;
}

export const pointDate = (value: string) => value.slice(0, 10).replaceAll('-', '/');

export function pointStamp(value: string | null): string {
  if (value === null) return stamp(value);
  const fraction = value.match(/\.(\d{1,6})(?:Z|[+-]00:00)$/)?.[1].replace(/0+$/, '');
  return stamp(value).replace(' UTC', `${fraction ? `.${fraction}` : ''} UTC`);
}
