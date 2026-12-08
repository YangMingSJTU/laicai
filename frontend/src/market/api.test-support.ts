// Synthetic API contracts for isolated tests, never imported by the running application.
import { monitorFixture } from '../platform/incident-monitor.test-support';
import type {
  CollectionStatus,
  Instrument,
  MarketCategories,
  Overview,
  Section,
  Watchlist,
} from './api';

export function categoryFixture(ids: string[]): MarketCategories {
  return {
    items: [
      { id: 'a-shares', label: 'A股', description: '中国内地上市证券。', instrument_ids: ids },
      { id: 'hong-kong', label: '港股', description: '香港市场尚未接入。', instrument_ids: [] },
      { id: 'us', label: '美股', description: '美国市场尚未接入。', instrument_ids: [] },
      { id: 'metals', label: '贵金属', description: '贵金属行情尚未接入。', instrument_ids: [] },
    ],
  };
}

export const TEST_COLLECTION_STATUS: CollectionStatus = {
  status: 'blocked',
  reason_code: 'CALENDAR_NOT_READY',
  metadata_as_of: null,
  worker_status: 'unknown',
  worker_last_scan: null,
  worker_reason: null,
  scheduler: 'worker_minute_scan',
  window: 'session_close+30m..session_close+6h',
  retry_minutes: 15,
  simulation_enabled: false,
  message: '测试合同：真实数据源与交易日历尚未核验。',
};

export const TEST_INSTRUMENT: Instrument = {
  id: 'XSHG:510300',
  symbol: '510300',
  venue: 'XSHG',
  name: '测试 ETF（接口夹具）',
  asset_type: 'etf',
  currency: 'CNY',
  timezone: 'Asia/Shanghai',
  verification_status: 'unverified',
  capabilities: Object.fromEntries(
    ['daily_bars', 'profile', 'distributions', 'research', 'simulation'].map((key) => [
      key,
      {
        status: key === 'simulation' ? 'disabled' : 'not_connected',
        reason_code: 'SOURCE_NOT_VERIFIED',
        reason: '测试合同：来源覆盖尚未核验。',
      },
    ]),
  ),
};
export const TEST_OVERVIEW: Overview = {
  instrument: TEST_INSTRUMENT,
  data_mode: 'unavailable',
  quote: null,
  metrics: [],
  strategy: null,
  quality: {
    status: 'not_connected',
    reason_code: 'SOURCE_NOT_VERIFIED',
    reason: '测试合同：真实数据源与交易日历尚未核验。',
  },
  view_context: { id: 'test-context:XSHG:510300', instrument_id: TEST_INSTRUMENT.id },
};
export const TEST_SECTION: Section = {
  instrument_id: TEST_INSTRUMENT.id,
  data_mode: 'unavailable',
  quality: TEST_OVERVIEW.quality,
  items: [],
  summary: null,
  next_cursor: null,
  as_of: null,
};
export const TEST_WATCH_ITEM = { instrument: TEST_INSTRUMENT, added_at: '2026-09-16T08:00:00Z' };

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

export function createTestService(initialSaved = false) {
  let saved = initialSaved;
  const fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const path = decodeURIComponent(url.pathname);
    if (path === '/api/v1/system/incident-monitor')
      return jsonResponse(
        monitorFixture(
          url.searchParams.get('scope') === 'fixture' ? 'fixture' : 'real',
          '2026-10-16T08:00:00Z',
        ),
      );
    if (path === '/api/v1/market-categories')
      return jsonResponse(categoryFixture([TEST_INSTRUMENT.id]));
    if (path === '/api/v1/research/collection-status') {
      return jsonResponse(TEST_COLLECTION_STATUS);
    }
    if (path === '/api/v1/research/runs') return jsonResponse({ items: [] });
    if (path === '/api/v1/watchlist') {
      const body: Watchlist = { items: saved ? [TEST_WATCH_ITEM] : [], total: saved ? 1 : 0 };
      return jsonResponse(body);
    }
    if (path === `/api/v1/watchlist/${TEST_INSTRUMENT.id}`) {
      saved = init?.method === 'PUT';
      return saved ? jsonResponse(TEST_WATCH_ITEM) : new Response(null, { status: 204 });
    }
    if (path === '/api/v1/instruments') {
      const q = url.searchParams.get('q')?.toLowerCase() ?? '';
      const matches = `${TEST_INSTRUMENT.name} ${TEST_INSTRUMENT.id}`.toLowerCase().includes(q);
      return jsonResponse({
        items: matches ? [TEST_INSTRUMENT] : [],
        catalog_source: 'configured_candidate',
      });
    }
    if (path.endsWith('/overview')) return jsonResponse(TEST_OVERVIEW);
    if (path.endsWith('/bars')) return jsonResponse({ ...TEST_SECTION, session_projection: null });
    return jsonResponse(TEST_SECTION);
  };
  return { fetch, isSaved: () => saved };
}
