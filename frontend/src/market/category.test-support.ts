// Synthetic HTTP contracts for interaction tests only; not live market acceptance.
// Non-TEST identities below exercise the real-response shape, never a real source claim.
import { categoryFixture, jsonResponse } from './api.test-support';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import { etfCoverageFixture } from './market-coverage.test-support';
import { marketRuleFixture } from '../strategies/market-rule.test-support';

export function createCategoryTestService() {
  const gold = publishedFixture('TEST:GOLD');
  gold.instrument.name = '合成黄金 ETF';
  gold.instrument.capabilities.research = {
    status: 'disabled',
    reason_code: 'QUOTE_ONLY',
    reason: '合成合同仅接入行情。',
  };
  gold.overview.strategy = null;
  gold.overview.view_context.strategy_result_id = null;
  gold.context.id = 'v1:synthetic-gold:none:watermark';
  gold.barResponse.coverage = etfCoverageFixture(gold.barResponse, gold.overview.provenance);
  const shanghai = publishedFixture('XSHG:SAME', '1'.repeat(64));
  const hongkong = publishedFixture('XHKG:SAME', '2'.repeat(64));
  for (const [item, name, currency, timezone, close, namespace] of [
    [shanghai, '合成同码 · 上海', 'CNY', 'Asia/Shanghai', '2.430', 1],
    [hongkong, '合成同码 · 香港', 'HKD', 'Asia/Hong_Kong', '9.870', 2],
  ] as const) {
    item.instrument.name = name;
    item.instrument.currency = currency;
    item.instrument.timezone = timezone;
    item.instrument.verification_status = 'verified';
    item.overview.data_mode = 'real';
    item.overview.quote.currency = currency;
    item.overview.quote.close = close;
    // Canonical references exercise the existing exact-link contract. They are
    // deterministic synthetic identities, not hashes of a real market source.
    item.observations.forEach((observation, index) => {
      observation.id = (namespace * 100 + index + 1).toString(16).padStart(64, '0');
      observation.snapshot_id =
        index === 0
          ? item.context.snapshot_id
          : (namespace * 1000 + index + 1).toString(16).padStart(64, '0');
    });
    item.overview.strategy = item.observations[0];
    item.context.strategy_result_id = item.overview.strategy.id;
    item.context.id = `v1:${item.context.snapshot_id}:${item.context.strategy_result_id}:24`;
    if (currency === 'HKD') {
      for (const key of ['open', 'high', 'low', 'previous_close'] as const)
        item.overview.quote[key] = (Number(item.overview.quote[key]) + 7.44).toFixed(3);
      item.barResponse.items = item.barResponse.items.map((bar) => ({
        ...bar,
        currency,
        open: (Number(bar.open) + 7.44).toFixed(3),
        high: (Number(bar.high) + 7.44).toFixed(3),
        low: (Number(bar.low) + 7.44).toFixed(3),
        close: (Number(bar.close) + 7.44).toFixed(3),
      }));
    }
    item.barResponse.data_mode = 'real';
    // Synthetic real-shape daily completion, not a real source collection.
    for (const bar of item.barResponse.items) {
      bar.completed_at = `${bar.trading_date}T09:30:00Z`;
      bar.received_at = `${bar.trading_date}T09:35:00Z`;
    }
    item.overview.quote.completed_at = `${item.overview.quote.trading_date}T09:30:00Z`;
    item.overview.quote.received_at = `${item.overview.quote.trading_date}T09:35:00Z`;
    item.overview.quote.as_of = item.overview.quote.completed_at;
    item.context.quote_cutoff = item.overview.quote.received_at;
    item.overview.provenance!.calendar_as_of = item.context.quote_cutoff;
    item.barResponse.coverage = etfCoverageFixture(item.barResponse, item.overview.provenance);
  }
  const fixtures = [gold, shanghai, hongkong];
  const fallback = createPublishedTestService(fixtures);
  const categories = categoryFixture([gold.instrument.id, shanghai.instrument.id]);
  categories.items[1].instrument_ids = [hongkong.instrument.id];
  categories.items[3].instrument_ids = [gold.instrument.id];
  const saved = new Set<string>();
  const calls: { path: string; method: string }[] = [];
  const state = { failCatalog: false, failCategories: false };
  async function fetch(input: RequestInfo | URL, init?: RequestInit) {
    const url = new URL(String(input), 'http://localhost');
    const path = decodeURIComponent(url.pathname);
    const method = init?.method ?? 'GET';
    calls.push({ path, method });
    if (path === '/api/v1/strategies/ma-5-20') {
      if (method !== 'GET') return jsonResponse({ detail: { code: 'METHOD_NOT_ALLOWED' } }, 405);
      const allowed = ['instrument_id', 'data_mode', 'context'];
      if (
        [...url.searchParams.keys()].some(
          (key) => !allowed.includes(key) || url.searchParams.getAll(key).length !== 1,
        )
      )
        return jsonResponse({ detail: { code: 'SYNTHETIC_QUERY_INVALID' } }, 422);
      const fixture = [shanghai, hongkong].find(
        (item) => item.instrument.id === url.searchParams.get('instrument_id'),
      );
      const context = url.searchParams.get('context') ?? undefined;
      if (
        !fixture ||
        url.searchParams.get('data_mode') !== 'real' ||
        (context !== undefined && context !== fixture.context.id)
      )
        return jsonResponse({ detail: { code: 'SYNTHETIC_CONTEXT_NOT_FOUND' } }, 404);
      const rule = marketRuleFixture({
        instrumentId: fixture.instrument.id,
        scope: 'real',
        ...(context === undefined ? {} : { context }),
      });
      rule.limitations = ['合成工程合同，不是真实市场或来源验收。', ...rule.limitations];
      if (context !== undefined) {
        const { inputs, ...observation } = fixture.observations[0];
        void inputs;
        rule.observation = observation;
        rule.view_context = { ...fixture.context };
      }
      return jsonResponse(rule);
    }
    if (path === '/api/v1/market-categories')
      return state.failCategories
        ? jsonResponse({ detail: { code: 'SYNTHETIC_FAILURE' } }, 503)
        : jsonResponse(categories);
    if (path === '/api/v1/instruments')
      return state.failCatalog
        ? jsonResponse({ detail: { code: 'SYNTHETIC_FAILURE' } }, 503)
        : jsonResponse({
            catalog_source: 'registered_catalog',
            items: fixtures
              .map((item) => item.instrument)
              .filter((item) =>
                `${item.id} ${item.name}`
                  .toLowerCase()
                  .includes((url.searchParams.get('q') ?? '').toLowerCase()),
              ),
          });
    if (path === '/api/v1/watchlist')
      return jsonResponse({
        items: fixtures
          .filter((item) => saved.has(item.instrument.id))
          .map((item) => ({ instrument: item.instrument, added_at: '2026-10-11T00:00:00Z' })),
        total: saved.size,
      });
    if (path.startsWith('/api/v1/watchlist/')) {
      const id = path.slice('/api/v1/watchlist/'.length);
      const item = fixtures.find((item) => item.instrument.id === id);
      if (!item) return jsonResponse({ detail: { code: 'INSTRUMENT_NOT_FOUND' } }, 404);
      if (method === 'PUT') {
        saved.add(id);
        return jsonResponse({ instrument: item.instrument, added_at: '2026-10-11T00:00:00Z' });
      }
      saved.delete(id);
      return new Response(null, { status: 204 });
    }
    if (path === '/api/v1/instruments/XHKG:SAME/bars')
      return jsonResponse({ detail: { code: 'SYNTHETIC_SOURCE_NOT_SUPPORTED' } }, 503);
    const response = await fallback.fetch(input);
    // Observation contracts also remain synthetic, with their requested mode intact.
    if (path.endsWith('/observations') && response.ok) {
      const body = await response.json();
      const fixture = fixtures.find((item) => path.includes(`/instruments/${item.instrument.id}/`));
      return jsonResponse({ ...body, data_mode: fixture?.overview.data_mode ?? body.data_mode });
    }
    return response;
  }
  return { fetch, fixtures, categories, saved, calls, state };
}
