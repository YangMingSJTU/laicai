// Public synthetic contracts only; never live collection, execution or financial evidence.
import type { Release } from './api';
import type { ReleaseBacktestReference } from './release-report-target-api';
import { releaseBacktestFixture } from './release-backtest.test-support';
import { directoryRelease, releaseBacktestsFixture } from './release-directory.test-support';

export function releaseReportTargetFixture(release: Release = directoryRelease(), ordinal = 1) {
  const page = releaseBacktestsFixture(release, ordinal);
  const frozen = releaseBacktestFixture(release, page.items[0]);
  const target = { runId: frozen.run.id, reportId: frozen.run.report_id! };
  const reference: ReleaseBacktestReference = {
    contract: 'strategy-release-backtest/v1',
    release_id: release.id,
    instrument_id: release.config.instrument_ids[0],
    scope: frozen.run.data_mode,
    config_hash: release.config_hash,
    code_hash: release.code_hash,
    checked_at: page.checked_at,
    item: frozen.run,
  };
  return { ...frozen, target, reference };
}
