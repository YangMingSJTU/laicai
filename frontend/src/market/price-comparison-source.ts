import {
  getOverview,
  getPublishedBars,
  MarketApiError,
  type Instrument,
  type PublishedBars,
  type PublishedMode,
  type PublishedOverview,
} from './api';
import type { Bar } from './fixtures';
import { validateEtfCoverageContext, type MarketCoverage } from './market-coverage-api';
import { getStockDaily, STOCK_DAILY_ID, type StockDailyReady } from './stock-daily-api';

/** A display projection of an already admitted source, never a financial input. */
export type PriceComparisonSource = {
  instrument: Instrument;
  mode: PublishedMode;
  bars: Bar[];
  coverage: MarketCoverage;
  identity: string;
  references: { label: string; value: string }[];
};

export function canCompareInstrument(instrument: Instrument, mode: PublishedMode): boolean {
  if (
    instrument.currency !== 'CNY' ||
    instrument.timezone !== 'Asia/Shanghai' ||
    (mode === 'fixture') !== instrument.id.startsWith('TEST:') ||
    (mode === 'fixture'
      ? instrument.verification_status !== 'fixture'
      : instrument.verification_status === 'fixture')
  )
    return false;
  const capability = instrument.capabilities.daily_bars;
  if (instrument.asset_type === 'etf') return capability?.status === 'available';
  // This is the existing saved-stock reader's exact scope, not generic stock support.
  return (
    mode === 'real' &&
    instrument.id === STOCK_DAILY_ID &&
    ((capability?.status === 'available' &&
      capability.reason_code === 'STOCK_DAILY_DISPLAY_VERIFIED') ||
      (capability?.status === 'disabled' &&
        capability.reason_code === 'STOCK_DAILY_BARS_NOT_APPROVED'))
  );
}

export function publishedComparisonSource(
  overview: PublishedOverview,
  bars: PublishedBars,
): PriceComparisonSource | undefined {
  const { instrument, data_mode: mode, view_context: context } = overview;
  if (
    instrument.asset_type !== 'etf' ||
    !canCompareInstrument(instrument, mode) ||
    bars.instrument_id !== instrument.id ||
    bars.data_mode !== mode ||
    !bars.items.length
  )
    return undefined;
  try {
    validateEtfCoverageContext(bars.coverage, context, instrument.timezone, overview.provenance);
  } catch {
    return undefined;
  }
  return {
    instrument,
    mode,
    bars: bars.items.map((bar) => ({ date: bar.trading_date, close: Number(bar.close) })),
    coverage: bars.coverage,
    identity: JSON.stringify(['etf', mode, instrument.id, context.snapshot_id]),
    references: [
      { label: '已保存快照', value: context.snapshot_id },
      { label: '原读取上下文', value: context.id },
      { label: '价格截止时点', value: context.quote_cutoff },
    ],
  };
}

export function stockComparisonSource(
  instrument: Instrument,
  response: StockDailyReady,
  selected: readonly { date: string; close: string }[] = response.snapshot.fact.rows,
): PriceComparisonSource | undefined {
  if (
    !canCompareInstrument(instrument, 'real') ||
    instrument.asset_type !== 'stock' ||
    response.instrument_id !== instrument.id ||
    !selected.length
  )
    return undefined;
  return {
    instrument,
    mode: 'real',
    bars: selected.map((bar) => ({ date: bar.date, close: Number(bar.close) })),
    coverage: response.coverage,
    identity: JSON.stringify(['stock', instrument.id, response.snapshot.id]),
    references: [
      { label: '独立日线快照', value: response.snapshot.id },
      { label: '原收取收据', value: response.receipt.id },
      { label: '本收据采集完成', value: response.receipt.completed_at },
    ],
  };
}

function abort(signal?: AbortSignal) {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
}

/** Only existing GET readers; a comparison never collects or approves a source. */
export async function loadPriceComparisonSource(
  instrument: Instrument,
  mode: PublishedMode,
  signal?: AbortSignal,
): Promise<PriceComparisonSource> {
  abort(signal);
  if (!canCompareInstrument(instrument, mode)) throw new MarketApiError('UNAVAILABLE', 403);
  if (instrument.asset_type === 'stock') {
    const response = await getStockDaily(instrument.id, signal);
    abort(signal);
    const source =
      response.availability === 'ready' ? stockComparisonSource(instrument, response) : undefined;
    if (!source) throw new MarketApiError('UNAVAILABLE', 503);
    return source;
  }
  const overview = await getOverview(instrument.id, signal);
  abort(signal);
  if (
    overview.data_mode === 'unavailable' ||
    overview.data_mode !== mode ||
    overview.instrument.asset_type !== instrument.asset_type ||
    !canCompareInstrument(overview.instrument, mode)
  )
    throw new MarketApiError('UNAVAILABLE', 403);
  const bars = await getPublishedBars(instrument.id, mode, overview.view_context.id, 'all', signal);
  abort(signal);
  const source = publishedComparisonSource(overview, bars);
  if (!source) throw new MarketApiError('INVALID_RESPONSE');
  return source;
}
