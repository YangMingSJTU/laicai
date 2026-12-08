// Explicit synthetic public contracts. Never imported by application code.
import { draftFixture, releaseFixture } from './strategy.test-support';
import { runtimeFixture, runningFixture } from './observation.test-support';
import {
  OVERVIEW_DEFAULTS,
  type OverviewOptions,
  type StrategyOverviewResponse,
} from './overview-api';

export const OVERVIEW_NOW = '2026-09-16T11:00:00Z';
export function overviewFixture(
  count = 2,
  options: OverviewOptions = {},
): StrategyOverviewResponse {
  const { scope = 'real', ...filters } = options;
  const result: StrategyOverviewResponse = {
    contract: 'strategy-overview/v1',
    scope,
    checked_at: OVERVIEW_NOW,
    expires_at: '2026-09-16T11:01:00Z',
    filters: { ...OVERVIEW_DEFAULTS, ...filters },
    capacity: 200,
    total: count,
    categories: [{ id: 'a-shares', label: 'A股' }],
    items: [],
  };
  for (let i = 0; i < count; i++) {
    const release = releaseFixture(draftFixture());
    release.id = `10000000-0000-4000-8000-${String(i + 1).padStart(12, '0')}`;
    release.version = i + 1;
    release.strategy_version_id = `strategy:${release.draft_id}:v${release.version}`;
    release.config.name = `独立研究版本 ${i + 1}`;
    release.config.instrument_ids = [scope === 'fixture' ? 'TEST:overview' : 'XSHG:510300'];
    release.published_at = '2026-09-16T10:00:00Z';
    Object.assign(release.instance, { release_id: release.id, updated_at: release.published_at });
    Object.assign(release.lifecycle, { release_id: release.id, updated_at: release.published_at });
    result.items.push({
      release,
      instrument: {
        id: release.config.instrument_ids[0],
        name: scope === 'fixture' ? 'TEST 总览夹具' : '沪深300ETF',
        symbol: scope === 'fixture' ? 'overview' : '510300',
        venue: scope === 'fixture' ? 'TEST' : 'XSHG',
        asset_type: 'etf',
        currency: 'CNY',
        timezone: 'Asia/Shanghai',
      },
      category_ids: scope === 'fixture' ? [] : ['a-shares'],
      runtime: runtimeFixture(release),
      visible_account_count: i === 0 ? 2 : 0,
    });
  }
  return result;
}
export function runningOverview() {
  const result = overviewFixture(1),
    row = result.items[0];
  row.runtime = runningFixture(row.release);
  row.runtime.last_run!.id = '20000000-0000-4000-8000-000000000001';
  row.runtime.latest_observation!.id = 'c'.repeat(64);
  row.runtime.latest_observation!.run_id = row.runtime.last_run!.id;
  row.runtime.latest_observation!.inputs.snapshot_id = 'd'.repeat(64);
  row.release.instance = structuredClone(row.runtime.instance);
  return result;
}
export const overviewResponse = (value: unknown = overviewFixture(), status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
