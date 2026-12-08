// Synthetic contracts only; never imported by running pages or read from ignored artifacts.
import type { MarketSummaries } from './market-summaries-api';

export function marketSummariesFixture(checkedAt = '2026-10-20T12:00:00Z'): MarketSummaries {
  return {
    contract: 'market-summaries/v1',
    checked_at: checkedAt,
    expires_at: new Date(Date.parse(checkedAt) + 60_000).toISOString(),
    items: [
      {
        instrument: {
          id: 'XSHG:510300',
          symbol: '510300',
          venue: 'XSHG',
          name: '沪深300 ETF（合成摘要）',
          asset_type: 'etf',
          currency: 'CNY',
          timezone: 'Asia/Shanghai',
        },
        availability: 'ready',
        reason_code: null,
        quality: { status: 'latest_completed', reason_code: 'LATEST_COMPLETED_SESSION' },
        quote: {
          price: '4.26',
          price_basis: 'unadjusted',
          unit: 'fund_unit',
          trading_date: '2026-10-20',
          completed_at: '2026-10-20T07:00:00Z',
          received_at: '2026-10-20T10:00:00Z',
          source_published_at: null,
          recorded_at: null,
          trade_status: null,
          comparison: {
            basis: 'prior_completed_close',
            reference_price: '4.25',
            reference_date: '2026-10-19',
            change: '0.01',
            change_percent: '0.24',
            direction: 'up',
          },
          anchors: {
            kind: 'etf_snapshot',
            snapshot_id: 'a'.repeat(64),
            observation_id: 'b'.repeat(64),
            bar_id: 'c'.repeat(64),
            previous_bar_id: 'd'.repeat(64),
          },
        },
      },
      {
        instrument: {
          id: 'XSHG:600519',
          symbol: '600519',
          venue: 'XSHG',
          name: '贵州茅台（合成摘要）',
          asset_type: 'stock',
          currency: 'CNY',
          timezone: 'Asia/Shanghai',
        },
        availability: 'ready',
        reason_code: null,
        quality: { status: 'older_snapshot', reason_code: 'LATER_COMPLETED_SESSION' },
        quote: {
          price: '1330',
          price_basis: 'unadjusted',
          unit: 'share',
          trading_date: '2026-10-19',
          completed_at: null,
          received_at: '2026-10-20T09:31:00Z',
          source_published_at: null,
          recorded_at: '2026-10-20T09:31:01Z',
          trade_status: 'trading',
          comparison: {
            basis: 'source_preclose',
            reference_price: '1320',
            reference_date: null,
            change: '10',
            change_percent: '0.76',
            direction: 'up',
          },
          anchors: {
            kind: 'stock_daily_receipt',
            snapshot_id: 'e'.repeat(64),
            receipt_id: 'f'.repeat(64),
            receipt_ordinal: 1,
            row_hash: '1'.repeat(64),
          },
        },
      },
    ],
  };
}
export function marketSummariesResponse(value: unknown = marketSummariesFixture(), status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}
