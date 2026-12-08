// Closed synthetic public contracts only. Never import from running application code.
import type { PublishedBars, PublishedOverview } from './api';
import type { StockDailyReady } from './stock-daily-api';
import { coverageLocalDay, coverageMicros, type MarketCoverage } from './market-coverage-api';

type EtfInput = Omit<PublishedBars, 'coverage' | 'session_projection'>;
type StockInput = Omit<StockDailyReady, 'coverage' | 'session_projection'>;
function clocks(floor: string, checkedAt?: string) {
  const checked = checkedAt ?? floor;
  return { checked_at: checked, expires_at: new Date(Date.parse(checked) + 60_000).toISOString() };
}
export function etfCoverageFixture(
  full: EtfInput,
  provenance?: PublishedOverview['provenance'],
  checkedAt?: string,
): MarketCoverage {
  const first = full.items[0],
    last = full.items.at(-1);
  if (!first || !last) throw new Error('FULL_SYNTHETIC_SNAPSHOT_REQUIRED');
  const completion = new Date(
    // This closed base fixture uses 07:00 calendar closes. This is not a
    // general derivation of trusted calendar completion from a public bar.
    Date.parse(last.completed_at) + (full.data_mode === 'fixture' ? 1_800_000 : 0),
  ).toISOString();
  const clock = clocks(
    new Date(
      Math.max(
        Date.parse(completion),
        Date.parse(full.view_context.quote_cutoff),
        Date.parse(provenance?.calendar_as_of ?? full.view_context.quote_cutoff),
      ),
    ).toISOString(),
    checkedAt,
  );
  const coveredEnd = provenance?.calendar_covered_end ?? last.trading_date;
  const unknown = coverageLocalDay(coverageMicros(clock.checked_at)!, 'Asia/Shanghai') > coveredEnd;
  return {
    contract: 'market-coverage/v1',
    status: unknown ? 'calendar_unknown' : 'complete',
    ...clock,
    anchor: { kind: 'etf', view_context: { ...full.view_context } },
    calendar: {
      calendar_id: 'synthetic-calendar-v1',
      evidence_hash: 'd'.repeat(64),
      sealed_hash: provenance?.calendar_id ?? 'c'.repeat(64),
      timezone: 'Asia/Shanghai',
      covered_start: provenance?.calendar_covered_start ?? first.trading_date,
      covered_end: coveredEnd,
      as_of: provenance?.calendar_as_of ?? full.view_context.quote_cutoff,
    },
    completion: {
      rule: full.data_mode === 'fixture' ? 'fixture_close_plus_30m' : 'baostock_1730',
      last_bar_completed_at: completion,
      next_session_completed_at: null,
    },
    range: {
      first_date: first.trading_date,
      last_date: last.trading_date,
      observed_count: full.items.length,
      expected_count: full.items.length,
    },
    later_completed_count: unknown ? null : 0,
    latest_completed_date: unknown ? null : last.trading_date,
  };
}
export function stockCoverageFixture(ready: StockInput, checkedAt?: string): MarketCoverage {
  const { fact } = ready.snapshot;
  const clock = clocks(ready.receipt.recorded_at, checkedAt);
  const unknown =
    coverageLocalDay(coverageMicros(clock.checked_at)!, 'Asia/Shanghai') >
    fact.calendar.covered_end;
  return {
    contract: 'market-coverage/v1',
    status: unknown ? 'calendar_unknown' : 'complete',
    ...clock,
    anchor: {
      kind: 'stock',
      instrument_id: ready.instrument_id,
      snapshot_id: ready.snapshot.id,
      receipt_id: ready.receipt.id,
      receipt_ordinal: ready.receipt.ordinal,
    },
    calendar: {
      calendar_id: fact.calendar.calendar_id,
      evidence_hash: fact.calendar.evidence_hash,
      sealed_hash: fact.calendar.raw_hash,
      timezone: 'Asia/Shanghai',
      covered_start: fact.calendar.covered_start,
      covered_end: fact.calendar.covered_end,
      as_of: ready.receipt.completed_at,
    },
    completion: {
      rule: 'baostock_1730',
      last_bar_completed_at: fact.range.last_date + 'T09:30:00Z',
      next_session_completed_at: null,
    },
    range: {
      first_date: fact.range.first_date,
      last_date: fact.range.last_date,
      observed_count: fact.rows.length,
      expected_count: fact.rows.length,
    },
    later_completed_count: unknown ? null : 0,
    latest_completed_date: unknown ? null : fact.range.last_date,
  };
}
