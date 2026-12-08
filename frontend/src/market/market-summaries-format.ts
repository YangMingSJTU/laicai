const SCALE = 10_000_000_000n;
const UNSIGNED = /^(?:0|[1-9]\d{0,17})(?:\.\d{1,9}[1-9]|\.[1-9])?$/;

/** Canonical plain decimals: no exponent, padding, trailing zero or float conversion. */
export function summaryDecimal(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    value === value.trim() &&
    value.length <= 29 &&
    UNSIGNED.test(value)
  );
}
export function isSummaryPrice(value: unknown): value is string {
  return summaryDecimal(value) && value !== '0';
}
function units(value: string) {
  if (!isSummaryPrice(value)) throw new Error('INVALID_SUMMARY_PRICE');
  const [whole, fraction = ''] = value.split('.');
  return BigInt(whole) * SCALE + BigInt(fraction.padEnd(10, '0'));
}
function decimal(value: bigint) {
  const absolute = value < 0n ? -value : value;
  const fraction = (absolute % SCALE).toString().padStart(10, '0').replace(/0+$/, '');
  return `${value < 0n ? '-' : ''}${absolute / SCALE}${fraction ? `.${fraction}` : ''}`;
}
/** A price-basis comparison, not an investment or total return. */
export function marketSummaryChange(price: string, reference: string) {
  const delta = units(price) - units(reference),
    prior = units(reference),
    absolute = delta < 0n ? -delta : delta,
    numerator = absolute * 10_000n;
  let hundredths = numerator / prior;
  if ((numerator % prior) * 2n >= prior) hundredths++;
  return {
    change: decimal(delta),
    change_percent: `${delta < 0n && hundredths !== 0n ? '-' : ''}${hundredths / 100n}.${(hundredths % 100n).toString().padStart(2, '0')}`,
    direction: delta > 0n ? 'up' : delta < 0n ? 'down' : 'flat',
  } as const;
}

const group = (value: string, positive: boolean) => {
  const negative = value.startsWith('-');
  const [whole, fraction] = (negative ? value.slice(1) : value).split('.');
  const nonzero = /[1-9]/.test(value);
  return `${negative ? '-' : positive && nonzero ? '+' : ''}${whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}${fraction === undefined ? '' : `.${fraction}`}`;
};
/** Preserve every source digit, including tiny changes and large prices. */
export function formatSummaryDecimal(value: string, showPlus = false) {
  const absolute = value.startsWith('-') ? value.slice(1) : value;
  if (!summaryDecimal(absolute) || value === '-0') throw new Error('INVALID_SUMMARY_DECIMAL');
  return group(value, showPlus);
}
export function formatSummaryPercent(value: string, showPlus = false) {
  if (value !== value.trim() || !/^-?(?:0|[1-9]\d{0,30})\.\d{2}$/.test(value) || value === '-0.00')
    throw new Error('INVALID_SUMMARY_PERCENT');
  return `${group(value, showPlus)}%`;
}
export function summaryPrice(value: string) {
  if (!isSummaryPrice(value)) throw new Error('INVALID_SUMMARY_PRICE');
  const formatted = formatSummaryDecimal(value),
    [whole, fraction = ''] = formatted.split('.');
  return `${whole}.${fraction.padEnd(2, '0')}`;
}
export function summaryComparison(value: {
  change: string;
  change_percent: string;
  direction: 'up' | 'down' | 'flat';
}) {
  return {
    delta: formatSummaryDecimal(value.change, true),
    percent: formatSummaryPercent(value.change_percent, true),
    direction: value.direction,
  };
}
