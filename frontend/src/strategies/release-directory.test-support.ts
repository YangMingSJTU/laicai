// Synthetic directory contracts only. Never imported by production readers.
import { createHash, webcrypto } from 'node:crypto';
import type { Release } from './api';
import type { BacktestRun } from './backtest-api';
import type {
  ReleaseAccount,
  ReleaseAccountsPage,
  ReleaseBacktestsPage,
} from './release-directory-api';
import { draftFixture, releaseFixture } from './strategy.test-support';

export const DIRECTORY_CHECKED = '2026-10-24T04:00:00.000001+00:00';
export function installReleaseDirectoryCrypto(
  stubGlobal: (name: string, value: unknown) => unknown,
) {
  stubGlobal('crypto', webcrypto);
}
export function directoryRelease(
  id = '10000000-0000-4000-8000-000000000001',
  instrumentId = 'TEST:RELEASE_DIRECTORY',
): Release {
  const release = releaseFixture(draftFixture());
  release.id = id;
  release.instance.release_id = id;
  release.lifecycle.release_id = id;
  release.config.instrument_ids = [instrumentId];
  release.strategy_version_id = `strategy:${release.draft_id}:v${release.version}`;
  return release;
}
export function directoryCanonical(value: unknown): string {
  if (Array.isArray(value)) return '[' + value.map(directoryCanonical).join(',') + ']';
  if (typeof value === 'object' && value !== null)
    return (
      '{' +
      Object.keys(value)
        .sort()
        .map(
          (key) =>
            JSON.stringify(key) + ':' + directoryCanonical((value as Record<string, unknown>)[key]),
        )
        .join(',') +
      '}'
    );
  return JSON.stringify(value);
}
export function directoryToken(value: unknown) {
  return Buffer.from(directoryCanonical(value)).toString('base64url');
}
export function directoryContext(release: Release, kind: 'accounts' | 'backtests', total: number) {
  return directoryToken({
    version: 1,
    kind: `release_${kind}`,
    database: 'd'.repeat(64),
    identity: {
      release_id: release.id,
      instrument_id: release.config.instrument_ids[0],
      scope: release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
      config_hash: release.config_hash,
      code_hash: release.code_hash,
      ...(kind === 'accounts' ? { include_archived: true } : {}),
    },
    limit: 20,
    members_hash: 'b'.repeat(64),
    members_count: total,
  });
}
export function directoryCursor(context: string, offset: number) {
  return directoryToken({ context_id: createHash('sha256').update(context).digest('hex'), offset });
}
export function directoryAccount(release: Release, index = 1): ReleaseAccount {
  return {
    account_id: `30000000-0000-4000-8000-${String(index).padStart(12, '0')}`,
    name: `登记账户 ${index}`,
    instrument_id: release.config.instrument_ids[0],
    scope: release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
    currency: 'CNY',
    created_at: '2026-10-23T12:00:00.000001+00:00',
    archived: index % 2 === 0,
    release_archived: release.archived,
    release: {
      id: release.id,
      version: release.version,
      algorithm_id: release.config.algorithm_id,
      published_at: release.published_at,
      config_hash: release.config_hash,
      code_hash: release.code_hash,
    },
  };
}
export function directoryBacktest(release: Release, index = 1): BacktestRun {
  const id = `40000000-0000-4000-8000-${String(index).padStart(12, '0')}`;
  return {
    id,
    release_id: release.id,
    dataset_id: 'dataset:directory-synthetic',
    kind: 'historical_backtest',
    data_mode: release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
    status: 'succeeded',
    reason_code: null,
    attempt: 1,
    created_at: '2026-10-23T12:00:00.000001+00:00',
    updated_at: '2026-10-23T12:01:00.000001+00:00',
    report_id: createHash('sha256').update(id).digest('hex'),
    instrument_id: release.config.instrument_ids[0],
    currency: 'CNY',
    start_at: '2026-09-01T08:00:00+00:00',
    end_at: '2026-09-30T08:00:00+00:00',
    initial_cash: '100000.00',
  };
}
export function releaseAccountsFixture(
  release = directoryRelease(),
  total = 21,
  offset = 0,
): ReleaseAccountsPage {
  const context = directoryContext(release, 'accounts', total);
  return {
    contract: 'strategy-release-accounts/v1',
    release_id: release.id,
    instrument_id: release.config.instrument_ids[0],
    scope: release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
    config_hash: release.config_hash,
    code_hash: release.code_hash,
    checked_at: DIRECTORY_CHECKED,
    context,
    total_count: total,
    next_cursor: offset + 20 < total ? directoryCursor(context, offset + 20) : null,
    items: Array.from({ length: total }, (_, index) =>
      directoryAccount(release, total - index),
    ).slice(offset, offset + 20),
    include_archived: true,
    simulation_enabled: false,
  };
}
export function releaseBacktestsFixture(
  release = directoryRelease(),
  total = 21,
  offset = 0,
): ReleaseBacktestsPage {
  const context = directoryContext(release, 'backtests', total);
  return {
    contract: 'strategy-release-backtests/v1',
    release_id: release.id,
    instrument_id: release.config.instrument_ids[0],
    scope: release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
    config_hash: release.config_hash,
    code_hash: release.code_hash,
    checked_at: DIRECTORY_CHECKED,
    context,
    total_count: total,
    next_cursor: offset + 20 < total ? directoryCursor(context, offset + 20) : null,
    items: Array.from({ length: total }, (_, index) =>
      directoryBacktest(release, total - index),
    ).slice(offset, offset + 20),
  };
}
export function directoryResponse(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}
