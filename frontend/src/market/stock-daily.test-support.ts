// Explicitly synthetic public DTOs, never imported by application code.
import { stockCoverageFixture } from './market-coverage.test-support';
import { sessionProjectionFixture } from './market-session-projection.test-support';
import {
  STOCK_DAILY_ID,
  STOCK_DAILY_SOURCE,
  STOCK_DAILY_REVIEW,
  STOCK_DAILY_CALENDAR_EVIDENCE,
  STOCK_DAILY_REFS,
  type StockDailyReady,
} from './stock-daily-api';
export function stockDailyFixture(): StockDailyReady {
  const started_at = '2026-10-20T10:00:00.123456Z';
  const completed_at = '2026-10-20T10:00:05.123456Z';
  const recorded_at = '2026-10-20T10:00:06.123456Z';
  const ready: Omit<StockDailyReady, 'coverage' | 'session_projection'> = {
    contract: 'stock-daily-read/v1',
    instrument_id: STOCK_DAILY_ID,
    availability: 'ready',
    reason_code: null,
    snapshot: {
      id: 'a'.repeat(64),
      started_at,
      completed_at,
      recorded_at,
      fact: {
        contract: 'stock-daily-display/v1',
        instrument_id: STOCK_DAILY_ID,
        source_id: STOCK_DAILY_SOURCE,
        source_review_hash: STOCK_DAILY_REVIEW,
        normalization_version: '600519-daily-display/v1',
        price_basis: 'unadjusted',
        currency: 'CNY',
        volume_unit: 'share',
        identity: {
          code: 'sh.600519',
          code_name: '贵州茅台',
          ipoDate: '2001-08-27',
          outDate: '',
          type: '1',
          status: '1',
        },
        range: {
          requested_start: '2026-01-05',
          requested_end: '2026-10-20',
          first_date: '2026-01-05',
          last_date: '2026-10-20',
          count: 3,
        },
        calendar: {
          calendar_id: 'baostock-xshg-2026',
          evidence_hash: STOCK_DAILY_CALENDAR_EVIDENCE,
          raw_hash: 'e'.repeat(64),
          covered_start: '2026-01-01',
          covered_end: '2026-12-31',
        },
        rows: [
          {
            date: '2026-01-05',
            open: '1400',
            high: '1410',
            low: '1390',
            close: '1405',
            preclose: '1400',
            volume: '100',
            amount: '140500',
            trade_status: 'trading',
            raw_hash: '1'.repeat(64),
          },
          {
            date: '2026-09-18',
            open: '1320',
            high: '1320',
            low: '1320',
            close: '1320',
            preclose: '1320',
            volume: '0',
            amount: '0',
            trade_status: 'suspended',
            raw_hash: '2'.repeat(64),
          },
          {
            date: '2026-10-20',
            open: '1322',
            high: '1331',
            low: '1318',
            close: '1330',
            preclose: '1320',
            volume: '3972894',
            amount: '5200000000.12',
            trade_status: 'trading',
            raw_hash: '3'.repeat(64),
          },
        ],
        source_refs: [...STOCK_DAILY_REFS],
      },
    },
    receipt: {
      id: 'b'.repeat(64),
      ordinal: 1,
      snapshot_id: 'a'.repeat(64),
      started_at,
      completed_at,
      recorded_at,
      evidence_digest: 'f'.repeat(64),
    },
  };
  const coverage = stockCoverageFixture(ready);
  return { ...ready, coverage, session_projection: sessionProjectionFixture(coverage) };
}
export const stockDailyEmpty = () => ({
  contract: 'stock-daily-read/v1',
  instrument_id: STOCK_DAILY_ID,
  availability: 'not_collected',
  reason_code: 'STOCK_DAILY_NOT_COLLECTED',
  snapshot: null,
  receipt: null,
  coverage: null,
  session_projection: null,
});
export const stockDailyResponse = (body: unknown = stockDailyFixture(), status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
