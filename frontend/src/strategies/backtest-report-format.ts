import { decimalText } from '../execution/account-format';

/** Display rounding only; never round the frozen report or use binary money. */
export const backtestNumeric = (value: string | null, digits = 2) =>
  decimalText(value, digits, digits === 0);

export function backtestPercent(value: string | null): string {
  if (value === null) return '—';
  const negative = value.startsWith('-');
  const [whole, fraction = ''] = (negative ? value.slice(1) : value).split('.');
  const scaled = `${negative ? '-' : ''}${whole}${fraction.padEnd(2, '0').slice(0, 2)}.${fraction.slice(2) || '0'}`;
  return `${decimalText(scaled, 2)}%`;
}
