import type { Instrument } from './api';
import type { MarketAnalysisMarkers } from './analysis-markers-api';

const identityFields = [
  'id',
  'symbol',
  'venue',
  'name',
  'asset_type',
  'currency',
  'timezone',
] as const;

/** A retained count or observation never follows a changed directory identity. */
export function analysisForInstrument(
  snapshot: MarketAnalysisMarkers | undefined,
  instrument: Instrument,
) {
  const item = snapshot?.items.find((entry) => entry.instrument.id === instrument.id);
  return item && identityFields.every((field) => item.instrument[field] === instrument[field])
    ? item
    : undefined;
}
