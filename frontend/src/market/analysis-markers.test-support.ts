// Explicit synthetic contracts. No application imports, ignored files or source IO.
import type { MarketAnalysisMarkers } from './analysis-markers-api';
export function analysisMarkersFixture(checkedAt = '2026-10-20T12:00:00Z'): MarketAnalysisMarkers {
  return {
    contract: 'market-analysis-markers/v1',
    scope: 'real',
    checked_at: checkedAt,
    expires_at: new Date(Date.parse(checkedAt) + 60_000).toISOString(),
    capacity: 200,
    items: [
      {
        instrument: {
          id: 'XSHG:510300',
          symbol: '510300',
          venue: 'XSHG',
          name: '沪深300 ETF（合成标记）',
          asset_type: 'etf',
          currency: 'CNY',
          timezone: 'Asia/Shanghai',
        },
        registered_release_count: 2,
        fixed_ma: {
          state: 'recorded',
          observation: {
            id: 'a'.repeat(64),
            kind: 'backfill',
            status: 'unavailable',
            reason_code: 'INSUFFICIENT_SAMPLES',
            decision_date: '2026-10-19',
            observed_at: '2026-10-20T10:00:00Z',
            snapshot_id: 'b'.repeat(64),
            input_hash: 'c'.repeat(64),
            strategy_version_id: 'ma-5-20/v1',
          },
          quality: { status: 'older_snapshot', reason_code: 'LATER_COMPLETED_SESSION' },
        },
      },
      {
        instrument: {
          id: 'XSHG:600519',
          symbol: '600519',
          venue: 'XSHG',
          name: '贵州茅台（合成标记）',
          asset_type: 'stock',
          currency: 'CNY',
          timezone: 'Asia/Shanghai',
        },
        registered_release_count: 0,
        fixed_ma: { state: 'not_applicable', observation: null, quality: null },
      },
    ],
  };
}
export function analysisMarkersResponse(value: unknown = analysisMarkersFixture(), status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}
