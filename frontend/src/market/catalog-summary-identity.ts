import type { Instrument } from './api';
import type { MarketSummaries } from './market-summaries-api';

const fields = ['id', 'symbol', 'venue', 'name', 'asset_type', 'currency', 'timezone'] as const;

/** Never pair a retained quote with a changed directory identity merely by symbol. */
export function summaryForInstrument(
  snapshot: MarketSummaries | undefined,
  instrument: Instrument,
) {
  const item = snapshot?.items.find((entry) => entry.instrument.id === instrument.id);
  return item && fields.every((field) => item.instrument[field] === instrument[field])
    ? item
    : undefined;
}
