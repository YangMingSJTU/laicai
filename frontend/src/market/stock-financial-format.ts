/** Shift an admitted decimal ratio to percent without binary floating-point loss. */
export function stockRatioPercent(value: string): string {
  const negative = value.startsWith('-');
  const [whole, fraction = ''] = (negative ? value.slice(1) : value).split('.');
  const digits = whole + fraction.padEnd(2, '0');
  const point = whole.length + 2;
  const integer = digits.slice(0, point).replace(/^0+(?=\d)/, '');
  const remainder = digits.slice(point);
  return `${negative ? '-' : ''}${integer}${remainder ? `.${remainder}` : ''}`;
}
