import { draftFixture, releaseFixture } from '../strategies/strategy.test-support';
import {
  observationFixture,
  runningFixture,
  OBSERVATION_NOW,
} from '../strategies/observation.test-support';
import type { StrategyObservation } from '../strategies/observation-api';
import type {
  MarketStrategySummary,
  MarketStrategyChoice,
  MarketStrategyDirectory,
  MarketStrategyHistory,
} from './market-strategy-api';

export const MARKET_STRATEGY_NOW = OBSERVATION_NOW;
export function marketStrategySummary(
  id = '10000000-0000-4000-8000-000000000001',
  instrumentId = 'TEST:MKT05',
): MarketStrategySummary {
  const release = releaseFixture(draftFixture(`00000000${id.slice(8)}`));
  release.id = release.instance.release_id = release.lifecycle.release_id = id;
  release.strategy_version_id = `strategy:${release.draft_id}:v${release.version}`;
  release.config.instrument_ids = [instrumentId];
  release.published_at =
    release.instance.updated_at =
    release.lifecycle.updated_at =
      '2026-09-15T11:00:00Z';
  const row = observationFixture(release, id.replaceAll('-', '').padStart(64, '0'));
  row.run_id = `30000000${id.slice(8)}`;
  row.inputs.snapshot_id = '9'.repeat(64);
  const runtime = runningFixture(release, row);
  release.instance = structuredClone(runtime.instance);
  return {
    contract: 'market-strategies/v1',
    scope: 'fixture',
    instrument_id: instrumentId,
    include_archived: false,
    as_of: MARKET_STRATEGY_NOW,
    release,
    runtime,
    instrument_research_enabled: true,
  };
}
export function marketStrategyChoice(summary = marketStrategySummary()): MarketStrategyChoice {
  const r = summary.release;
  return {
    release_id: r.id,
    draft_id: r.draft_id,
    name: r.config.name,
    version: r.version,
    strategy_version_id: r.strategy_version_id,
    algorithm_id: r.config.algorithm_id,
    config_hash: r.config_hash,
    code_hash: r.code_hash,
    published_at: r.published_at,
    archived: r.archived,
  };
}
export function marketStrategyDirectory(
  items = [marketStrategyChoice()],
  summary = marketStrategySummary(),
): MarketStrategyDirectory {
  return {
    contract: 'market-strategies/v1',
    scope: summary.scope,
    instrument_id: summary.instrument_id,
    include_archived: summary.include_archived,
    as_of: summary.as_of,
    context: 'directory-context-1',
    total_count: items.length,
    items,
    next_cursor: null,
  };
}
export function marketStrategyHistory(
  summary = marketStrategySummary(),
  items: StrategyObservation[] = [summary.runtime.latest_observation!],
): MarketStrategyHistory {
  return {
    contract: summary.contract,
    scope: summary.scope,
    instrument_id: summary.instrument_id,
    include_archived: summary.include_archived,
    as_of: summary.as_of,
    context: 'history-context-1',
    release_id: summary.release.id,
    strategy_version_id: summary.release.strategy_version_id,
    config_hash: summary.release.config_hash,
    code_hash: summary.release.code_hash,
    total_count: items.length,
    items,
    next_cursor: null,
  };
}
