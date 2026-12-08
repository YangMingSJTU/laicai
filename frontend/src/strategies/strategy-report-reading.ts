import { validStrategyInstrument } from './strategy-links';

export const REPORT_READING_STORAGE = 'laicai.strategy-report-reading.v1';
export const REPORT_READING_CONTRACT = 'strategy-report-reading/v1';
export const REPORT_READING_MAX_IDENTITIES = 100;
export const REPORT_READING_MAX_RAW = 131_072;
export const REPORT_READING_MAX_COUNT = 10_000;
export const REPORT_DETAIL_KEYS = [
  'manifest',
  'environment',
  'strategyTrades',
  'strategyPositions',
  'strategyEvents',
  'benchmarkTrades',
] as const;
export const REPORT_ROW_KEYS = [
  'strategyTrades',
  'strategyPositions',
  'strategyEvents',
  'benchmarkTrades',
] as const;
export type ReportDetailKey = (typeof REPORT_DETAIL_KEYS)[number];
export type ReportRowKey = (typeof REPORT_ROW_KEYS)[number];
export type ReportReadingIdentity = Readonly<{
  scope: 'real' | 'fixture';
  instrumentId: string;
  releaseId: string;
  reportHash: string;
}>;
export type ReportReading = {
  details: Record<ReportDetailKey, boolean>;
  counts: Record<ReportRowKey, number>;
};
type Item = { identity: ReportReadingIdentity; reading: ReportReading };
type Saved = { contract: typeof REPORT_READING_CONTRACT; items: Item[] };
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const hash = /^[0-9a-f]{64}$/;
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const keys = (value: Record<string, unknown>, expected: readonly string[]) =>
  Object.keys(value).sort().join(',') === [...expected].sort().join(',');

export function validReportReadingIdentity(value: unknown): value is ReportReadingIdentity {
  return (
    object(value) &&
    keys(value, ['scope', 'instrumentId', 'releaseId', 'reportHash']) &&
    (value.scope === 'real' || value.scope === 'fixture') &&
    typeof value.instrumentId === 'string' &&
    validStrategyInstrument(value.instrumentId) &&
    (value.scope === 'fixture') === value.instrumentId.startsWith('TEST:') &&
    typeof value.releaseId === 'string' &&
    uuid.test(value.releaseId) &&
    typeof value.reportHash === 'string' &&
    hash.test(value.reportHash)
  );
}
export function reportReadingKey(identity: ReportReadingIdentity): string | null {
  return validReportReadingIdentity(identity)
    ? JSON.stringify([
        identity.scope,
        identity.instrumentId,
        identity.releaseId,
        identity.reportHash,
      ])
    : null;
}
export function emptyReportReading(): ReportReading {
  return {
    details: {
      manifest: false,
      environment: false,
      strategyTrades: false,
      strategyPositions: false,
      strategyEvents: false,
      benchmarkTrades: false,
    },
    counts: { strategyTrades: 20, strategyPositions: 20, strategyEvents: 20, benchmarkTrades: 20 },
  };
}
function validCount(value: unknown): value is number {
  return (
    typeof value === 'number' &&
    Number.isSafeInteger(value) &&
    value >= 20 &&
    value <= REPORT_READING_MAX_COUNT &&
    value % 20 === 0
  );
}
function validReading(value: unknown): value is ReportReading {
  if (!object(value) || !keys(value, ['details', 'counts'])) return false;
  const details = value.details;
  const counts = value.counts;
  return (
    object(details) &&
    keys(details, REPORT_DETAIL_KEYS) &&
    REPORT_DETAIL_KEYS.every((key) => typeof details[key] === 'boolean') &&
    object(counts) &&
    keys(counts, REPORT_ROW_KEYS) &&
    REPORT_ROW_KEYS.every((key) => validCount(counts[key]))
  );
}
function readSaved(): Saved {
  const empty: Saved = { contract: REPORT_READING_CONTRACT, items: [] };
  try {
    const raw = sessionStorage.getItem(REPORT_READING_STORAGE);
    if (typeof raw !== 'string' || raw.length > REPORT_READING_MAX_RAW) return empty;
    const parsed: unknown = JSON.parse(raw);
    if (
      JSON.stringify(parsed) !== raw ||
      !object(parsed) ||
      !keys(parsed, ['contract', 'items']) ||
      parsed.contract !== REPORT_READING_CONTRACT ||
      !Array.isArray(parsed.items) ||
      parsed.items.length > REPORT_READING_MAX_IDENTITIES
    )
      return empty;
    const identities = new Set<string>();
    for (const item of parsed.items) {
      if (
        !object(item) ||
        !keys(item, ['identity', 'reading']) ||
        !validReportReadingIdentity(item.identity) ||
        !validReading(item.reading)
      )
        return empty;
      const key = reportReadingKey(item.identity)!;
      if (identities.has(key)) return empty;
      identities.add(key);
    }
    return parsed as Saved;
  } catch {
    return empty;
  }
}
export function readReportReading(identity: ReportReadingIdentity): ReportReading {
  const key = reportReadingKey(identity);
  if (key === null) return emptyReportReading();
  return (
    readSaved().items.find((item) => reportReadingKey(item.identity) === key)?.reading ??
    emptyReportReading()
  );
}
export function saveReportReading(identity: ReportReadingIdentity, reading: ReportReading): void {
  const key = reportReadingKey(identity);
  if (key === null || !validReading(reading)) return;
  const saved = readSaved();
  saved.items = saved.items.filter((item) => reportReadingKey(item.identity) !== key);
  saved.items.push({ identity, reading });
  saved.items = saved.items.slice(-REPORT_READING_MAX_IDENTITIES);
  try {
    const raw = JSON.stringify(saved);
    if (raw.length <= REPORT_READING_MAX_RAW) sessionStorage.setItem(REPORT_READING_STORAGE, raw);
  } catch {
    // The caller retains its mounted UI state if session storage is unavailable.
  }
}

/** Counts are local presentation batches, never remote pagination or row facts. */
export function reportCountPreference(displayCount: number): number {
  return Number.isFinite(displayCount)
    ? Math.min(REPORT_READING_MAX_COUNT, Math.max(20, Math.ceil(displayCount / 20) * 20))
    : 20;
}
export function reportVisibleCount(preference: number, actualRows: number): number {
  if (!Number.isSafeInteger(actualRows) || actualRows < 0) return 0;
  return Math.min(validCount(preference) ? preference : 20, actualRows);
}
