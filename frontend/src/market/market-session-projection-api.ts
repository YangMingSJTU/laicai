import { coverageDay, type MarketCoverage } from './market-coverage-api';

export type MarketSessionProjection = {
  contract: 'market-session-projection/v1';
  missing_completed_dates: string[];
};

export class MarketSessionProjectionError extends Error {
  constructor() {
    super('INVALID_MARKET_SESSION_PROJECTION');
    this.name = 'MarketSessionProjectionError';
  }
}

const fail = (): never => {
  throw new MarketSessionProjectionError();
};

/** Admit only alongside the already parsed coverage from this same response. */
export function parseMarketSessionProjection(
  value: unknown,
  coverage: MarketCoverage | null,
): MarketSessionProjection | null {
  if (coverage === null || coverage.status === 'calendar_unknown') {
    if (value !== null) return fail();
    return null;
  }
  if (
    typeof value !== 'object' ||
    value === null ||
    Array.isArray(value) ||
    Object.keys(value).length !== 2 ||
    !Object.hasOwn(value, 'contract') ||
    !Object.hasOwn(value, 'missing_completed_dates')
  )
    return fail();
  const projection = value as Record<string, unknown>;
  const dates = projection.missing_completed_dates;
  if (
    projection.contract !== 'market-session-projection/v1' ||
    !Array.isArray(dates) ||
    dates.length > 10_000 ||
    dates.length !== coverage.later_completed_count
  )
    return fail();
  if (coverage.status === 'complete') {
    if (dates.length !== 0) return fail();
  } else {
    const latest = coverage.latest_completed_date;
    if (!coverageDay(latest) || dates.length === 0 || dates.at(-1) !== latest) return fail();
    let previous = coverage.range.last_date;
    for (const date of dates) {
      if (!coverageDay(date) || date <= previous || date > latest) return fail();
      previous = date;
    }
  }
  return value as MarketSessionProjection;
}
