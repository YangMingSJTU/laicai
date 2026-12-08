import {
  formatSummaryDecimal,
  formatSummaryPercent,
  marketSummaryChange,
} from '../market/market-summaries-format';
import { canonicalMonitorPrice } from './monitor-contract';

/** Reuse the market's exact-decimal comparison and HALF_UP rounding. */
export function monitorPriceChange(price: string, previousClose: string) {
  const result = marketSummaryChange(
    canonicalMonitorPrice(price),
    canonicalMonitorPrice(previousClose),
  );
  return {
    direction: result.direction,
    delta: formatSummaryDecimal(result.change, true),
    percent:
      result.change_percent === '0.00' && result.direction !== 'flat'
        ? `${result.direction === 'up' ? '微涨' : '微跌'} <0.01%`
        : formatSummaryPercent(result.change_percent, true),
  };
}
