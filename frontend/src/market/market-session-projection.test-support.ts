// Closed synthetic projection dates must be supplied explicitly, never inferred.
import type { MarketCoverage } from './market-coverage-api';
import type { MarketSessionProjection } from './market-session-projection-api';

export function sessionProjectionFixture(
  coverage: MarketCoverage | null,
  missingCompletedDates: readonly string[] = [],
): MarketSessionProjection | null {
  if (coverage === null || coverage.status === 'calendar_unknown') return null;
  return {
    contract: 'market-session-projection/v1',
    missing_completed_dates: [...missingCompletedDates],
  };
}
