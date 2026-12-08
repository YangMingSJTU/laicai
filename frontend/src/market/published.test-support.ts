// Synthetic HTTP contracts only. Never imported by the running application.
import type {
  Instrument,
  ObservationEvidence,
  PublishedBar,
  PublishedOverview,
  PublishedMode,
} from './api';
import { etfCoverageFixture } from './market-coverage.test-support';
import { sessionProjectionFixture } from './market-session-projection.test-support';
import {
  jsonResponse,
  categoryFixture,
  TEST_COLLECTION_STATUS,
  TEST_INSTRUMENT,
  TEST_SECTION,
} from './api.test-support';

export function publishedFixture(id = 'TEST:SNAPSHOT', snapshot = 'snapshot-v1') {
  const instrument: Instrument = {
    ...TEST_INSTRUMENT,
    id,
    venue: id.split(':')[0],
    symbol: id.split(':')[1],
    name: `工程验收 ETF ${id}`,
    verification_status: 'fixture',
    capabilities: {
      ...TEST_INSTRUMENT.capabilities,
      daily_bars: {
        status: 'available',
        reason_code: 'FIXTURE_ONLY',
        reason: '测试快照，不是真实数据。',
      },
    },
  };
  const dates: string[] = [];
  for (let offset = 0; dates.length < 44; offset++) {
    const day = new Date(Date.UTC(2026, 5, 1 + offset));
    if (day.getUTCDay() !== 0 && day.getUTCDay() !== 6) dates.push(day.toISOString().slice(0, 10));
  }
  const bars: PublishedBar[] = dates.map((day, index) => ({
    id: `${snapshot}-bar-${index}`,
    trading_date: day,
    open: String(2 + index / 100),
    close: String(2 + index / 100),
    high: String(2.01 + index / 100),
    low: String(1.99 + index / 100),
    volume: '100000',
    turnover: '243000',
    currency: 'CNY',
    volume_unit: 'share',
    completed_at: `${day}T07:00:00Z`,
    received_at: `${day}T07:30:00Z`,
    source_published_at: null,
    source_id: 'synthetic-feed',
    raw_hash: 'a'.repeat(64),
    price_basis: 'unadjusted',
    normalization_version: 'fixture-v1',
    revises_id: null,
  }));
  const observations: ObservationEvidence[] = bars
    .slice(20)
    .map<ObservationEvidence>((bar, index) => ({
      id: `${snapshot}-observation-${index}`,
      strategy_version_id: 'ma-5-20/v1',
      kind: index === 23 ? 'formal' : 'backfill',
      status: 'bullish',
      reason_code: null,
      decision_date: bar.trading_date,
      observed_at: `${bar.trading_date}T08:00:00Z`,
      ma5: String(Number(bar.close) - 0.02),
      ma20: String(Number(bar.close) - 0.095),
      snapshot_id: index === 23 ? snapshot : `${snapshot}-${index}`,
      input_hash: 'b'.repeat(64),
      run_id: `test-run-${index}`,
      attempt: 1,
      revises_id: null,
      inputs: {
        calendar_id: 'c'.repeat(64),
        cutoff: `${bar.trading_date}T07:30:00Z`,
        sample_count: index + 21,
        bars: bars.slice(index + 1, index + 21),
      },
    }))
    .reverse();
  const last = bars.at(-1)!;
  const context: PublishedOverview['view_context'] = {
    id: `opaque:${id}:${snapshot}`,
    instrument_id: id,
    snapshot_id: snapshot,
    quote_cutoff: `${last.trading_date}T07:30:00Z`,
    strategy_result_id: observations[0].id,
  };
  const overview: PublishedOverview = {
    instrument,
    data_mode: 'fixture',
    quote: {
      ...last,
      previous_close: '2.42',
      change: '0.01',
      change_ratio: String(0.01 / 2.42),
      as_of: last.completed_at,
    },
    metrics: [],
    strategy: observations[0],
    strategy_lagging: false,
    strategy_inputs_changed: false,
    quality: {
      status: 'valid',
      reason_code: null,
      reason: '已完成测试日线；不复权价格不代表总收益。',
    },
    view_context: context,
    provenance: {
      calendar_id: 'c'.repeat(64),
      calendar_covered_start: dates[0],
      calendar_covered_end: dates.at(-1)!,
      calendar_as_of: context.quote_cutoff,
      input_hash: 'b'.repeat(64),
      source_evidence: {
        evidence_refs: ['https://example.org/data/daily-bars', 'TEST:source-audit-v1'],
      },
      calendar_evidence: {
        evidence_refs: ['https://example.org/calendar', 'TEST:calendar-audit-v1'],
      },
    },
  };
  const full = {
    instrument_id: id,
    data_mode: 'fixture' as PublishedMode,
    quality: overview.quality,
    items: bars.map((bar, index) => ({
      ...bar,
      ma5: index >= 4 ? String(Number(bar.close) - 0.02) : null,
      ma20: index >= 19 ? String(Number(bar.close) - 0.095) : null,
    })),
    next_cursor: null,
    as_of: last.trading_date,
    view_context: context,
  };
  const coverage = etfCoverageFixture(full, overview.provenance);
  const barResponse = { ...full, coverage, session_projection: sessionProjectionFixture(coverage) };
  return { instrument, overview, barResponse, observations, context };
}

export function createPublishedTestService(fixtures = [publishedFixture()]) {
  const calls: URL[] = [];
  const state = {
    failBars: false,
    failOverview: false,
    failCollection: false,
    failRuns: false,
    failNextPage: false,
    useNewSnapshot: false,
  };
  async function fetch(input: RequestInfo | URL): Promise<Response> {
    const url = new URL(String(input), 'http://localhost');
    calls.push(url);
    const path = decodeURIComponent(url.pathname);
    if (path === '/api/v1/market-categories')
      return jsonResponse(categoryFixture(fixtures.map((item) => item.instrument.id)));
    if (path === '/api/v1/research/collection-status')
      return state.failCollection
        ? jsonResponse({ detail: { code: 'TEST_UNAVAILABLE' } }, 503)
        : jsonResponse({
            ...TEST_COLLECTION_STATUS,
            message: '测试合同：快照可读，不代表真实自动采集已启用。',
          });
    if (path === '/api/v1/research/runs')
      return state.failRuns
        ? jsonResponse({ detail: { code: 'TEST_UNAVAILABLE' } }, 503)
        : jsonResponse({ items: [] });
    if (path === '/api/v1/watchlist') return jsonResponse({ items: [], total: 0 });
    if (path === '/api/v1/instruments')
      return jsonResponse({
        catalog_source: 'configured_candidate',
        items: fixtures.map((item) => item.instrument),
      });
    const fixture = fixtures.find((item) => path.includes(`/instruments/${item.instrument.id}/`));
    if (!fixture) return jsonResponse({ detail: { code: 'INSTRUMENT_NOT_FOUND' } }, 404);
    const current = state.useNewSnapshot
      ? publishedFixture(fixture.instrument.id, 'snapshot-v2')
      : fixture;
    if (path.endsWith('/overview'))
      return state.failOverview
        ? jsonResponse({ detail: { code: 'TEST_UNAVAILABLE' } }, 503)
        : jsonResponse(current.overview);
    if (path.endsWith('/profile') || path.endsWith('/distributions'))
      return jsonResponse({ ...TEST_SECTION, instrument_id: current.instrument.id });
    if (url.searchParams.get('view_context') !== current.context.id)
      return jsonResponse({ detail: { code: 'VIEW_CONTEXT_MISMATCH' } }, 409);
    if (path.endsWith('/bars'))
      return state.failBars
        ? jsonResponse({ detail: { code: 'TEST_UNAVAILABLE' } }, 503)
        : jsonResponse(current.barResponse);
    const before = Number(url.searchParams.get('cursor')?.split(':').at(-1) ?? 0);
    const limit = Number(url.searchParams.get('limit') ?? 20);
    if (before && state.failNextPage)
      return jsonResponse({ detail: { code: 'TEST_UNAVAILABLE' } }, 503);
    return jsonResponse({
      instrument_id: current.instrument.id,
      data_mode: 'fixture',
      items: current.observations.slice(before, before + limit),
      next_cursor:
        before + limit >= current.observations.length
          ? null
          : `cursor:${current.context.id}:${before + limit}`,
      as_of: current.context.quote_cutoff,
      view_context: current.context,
    });
  }
  return { fetch, calls, state };
}
