// Preserve every financial digit before display rounding; never use binary floats.
export function decimalText(value: string | null, digits: number, trim = false): string {
  if (value === null) return '—';
  const negative = value.startsWith('-');
  const [integer, fraction = ''] = (negative ? value.slice(1) : value).split('.');
  const scale = 10n ** BigInt(digits);
  let units = BigInt(integer) * scale + BigInt(fraction.slice(0, digits).padEnd(digits, '0'));
  if (fraction.length > digits && fraction[digits] >= '5') units += 1n;
  const whole = (units / scale).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const remainder = (units % scale).toString().padStart(digits, '0');
  const decimals = trim ? remainder.replace(/0+$/, '') : remainder;
  return `${negative && units !== 0n ? '-' : ''}${whole}${decimals ? `.${decimals}` : ''}`;
}
export const money = (value: string | null) => decimalText(value, 2);
export const quantity = (value: string) => decimalText(value, 12, true);
export const stamp = (value: string | null) =>
  value === null
    ? '尚未确认'
    : `${new Intl.DateTimeFormat('zh-CN', { timeZone: 'UTC', dateStyle: 'short', timeStyle: 'medium', hour12: false }).format(new Date(value))} UTC`;
