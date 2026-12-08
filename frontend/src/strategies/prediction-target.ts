export type PredictionTarget = {
  kind: 'direction';
  horizon_sessions: number;
  up_threshold: string;
  down_threshold: string;
  return_basis: 'close_to_close_price';
  price_basis: 'unadjusted';
};

export const defaultPredictionTarget = (): PredictionTarget => ({
  kind: 'direction',
  horizon_sessions: 5,
  up_threshold: '0.01',
  down_threshold: '-0.01',
  return_basis: 'close_to_close_price',
  price_basis: 'unadjusted',
});

export function predictionTargetIssue(target: PredictionTarget | null | undefined): string | null {
  if (target == null) return null;
  if (
    !Number.isInteger(target.horizon_sessions) ||
    target.horizon_sessions < 1 ||
    target.horizon_sessions > 60
  )
    return '预测跨度需为 1–60 个交易日的整数。';
  const decimal = (value: unknown) =>
    typeof value === 'string' && /^-?\d+(?:\.\d{1,10})?$/.test(value);
  if (
    !decimal(target.up_threshold) ||
    Number(target.up_threshold) <= 0 ||
    Number(target.up_threshold) > 1
  )
    return '上涨阈值需大于 0 且不超过 1，最多保留 10 位小数。';
  if (
    !decimal(target.down_threshold) ||
    Number(target.down_threshold) < -1 ||
    Number(target.down_threshold) >= 0
  )
    return '下跌阈值需不小于 -1 且小于 0，最多保留 10 位小数。';
  return null;
}

export function isPredictionTarget(value: unknown): boolean {
  if (value == null) return true;
  if (typeof value !== 'object' || Array.isArray(value)) return false;
  const target = value as PredictionTarget;
  return (
    target.kind === 'direction' &&
    target.return_basis === 'close_to_close_price' &&
    target.price_basis === 'unadjusted' &&
    predictionTargetIssue(target) === null
  );
}
