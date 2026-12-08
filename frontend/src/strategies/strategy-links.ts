/** Exact read-only destinations; fixed market observations are not releases. */
export type ReleaseReportTarget = { runId: string; reportId: string };
export type StrategyTarget =
  | {
      kind: 'release';
      releaseId: string;
      scope: 'real' | 'fixture';
      instrumentId: string;
      report?: ReleaseReportTarget;
    }
  | { kind: 'market-rule'; instrumentId: string; scope: 'real' | 'fixture'; context?: string };
export type StrategyDestination = StrategyTarget | { kind: 'none' | 'invalid' };

const releaseKeys = ['release', 'release_scope', 'release_instrument'];
const reportKeys = ['release_run', 'release_report'];
const marketKeys = ['market_strategy', 'market_instrument', 'market_mode', 'market_context'];
const predictionKeys = ['prediction_release', 'prediction_scope', 'prediction_mode'];
const returnKey = 'strategy_from';
const returnPages = ['market', 'simulation', 'strategies'] as const;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const reportHash = /^[0-9a-f]{64}$/;
function validReportTarget(value: unknown): value is ReleaseReportTarget {
  return (
    typeof value === 'object' &&
    value !== null &&
    !Array.isArray(value) &&
    Object.keys(value).sort().join(',') === 'reportId,runId' &&
    'runId' in value &&
    typeof value.runId === 'string' &&
    uuid.test(value.runId) &&
    'reportId' in value &&
    typeof value.reportId === 'string' &&
    reportHash.test(value.reportId)
  );
}
export const validStrategyInstrument = (value: string) =>
  value.length <= 64 && /^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$/.test(value);
export function validMarketStrategyContext(value: string) {
  const match = /^v1:([0-9a-f]{64}):(none|[0-9a-f]{64}):([1-9][0-9]{0,18})$/.exec(value);
  return match !== null && BigInt(match[3]) <= 9223372036854775807n;
}
export function parseStrategyTarget(search: string): StrategyDestination {
  const params = new URLSearchParams(search);
  const releaseRequested = [...releaseKeys, ...reportKeys].some((key) => params.has(key));
  const marketRequested = marketKeys.some((key) => params.has(key));
  if (!releaseRequested && !marketRequested)
    return { kind: params.has(returnKey) ? 'invalid' : 'none' };
  const invalid: StrategyDestination = { kind: 'invalid' };
  if (
    (releaseRequested && marketRequested) ||
    predictionKeys.some((key) => params.has(key)) ||
    params.getAll(returnKey).length > 1 ||
    (params.has(returnKey) && !returnPages.some((page) => page === params.get(returnKey))) ||
    params.getAll('page').length !== 1 ||
    params.get('page') !== 'strategies' ||
    [...releaseKeys, ...reportKeys, ...marketKeys].some((key) => params.getAll(key).length > 1)
  )
    return invalid;
  if (releaseRequested) {
    const releaseId = params.get('release') ?? '';
    const scope = params.get('release_scope');
    const instrumentId = params.get('release_instrument') ?? '';
    if (
      !releaseKeys.every((key) => params.getAll(key).length === 1) ||
      !uuid.test(releaseId) ||
      (scope !== 'real' && scope !== 'fixture') ||
      !validStrategyInstrument(instrumentId) ||
      (scope === 'fixture') !== instrumentId.startsWith('TEST:')
    )
      return invalid;
    const reportRequested = reportKeys.some((key) => params.has(key));
    let report: ReleaseReportTarget | undefined;
    if (reportRequested) {
      const selected = {
        runId: params.get('release_run'),
        reportId: params.get('release_report'),
      };
      if (
        !reportKeys.every((key) => params.getAll(key).length === 1) ||
        !validReportTarget(selected)
      )
        return invalid;
      report = selected;
    }
    return {
      kind: 'release',
      releaseId,
      scope,
      instrumentId,
      ...(report === undefined ? {} : { report }),
    };
  }
  const instrumentId = params.get('market_instrument') ?? '';
  const scope = params.get('market_mode');
  const context = params.get('market_context') ?? undefined;
  if (
    !marketKeys.slice(0, 3).every((key) => params.getAll(key).length === 1) ||
    params.get('market_strategy') !== 'ma-5-20' ||
    !validStrategyInstrument(instrumentId) ||
    (scope !== 'real' && scope !== 'fixture') ||
    (scope === 'real' && instrumentId.startsWith('TEST:')) ||
    (scope === 'fixture' && context !== undefined && !instrumentId.startsWith('TEST:')) ||
    (context !== undefined && !validMarketStrategyContext(context))
  )
    return invalid;
  return {
    kind: 'market-rule',
    instrumentId,
    scope,
    ...(context === undefined ? {} : { context }),
  };
}

export function clearStrategyFocus(params: URLSearchParams) {
  for (const key of [...releaseKeys, ...reportKeys, ...marketKeys, ...predictionKeys, returnKey])
    params.delete(key);
}
function workspaceUrl(baseHref: string) {
  const url = new URL(baseHref);
  clearStrategyFocus(url.searchParams);
  url.searchParams.set('page', 'strategies');
  url.hash = '';
  return url;
}
export function strategyWorkspaceUrl(baseHref = window.location.href) {
  const url = workspaceUrl(baseHref);
  return `${url.pathname}${url.search}`;
}
export function strategyTargetUrl(target: StrategyTarget, baseHref = window.location.href) {
  const originalPage = new URL(baseHref).searchParams.get('page');
  const url = workspaceUrl(baseHref);
  url.searchParams.set(
    returnKey,
    returnPages.some((page) => page === originalPage)
      ? originalPage!
      : target.kind === 'market-rule'
        ? 'market'
        : 'strategies',
  );
  if (target.kind === 'release') {
    url.searchParams.set('release', target.releaseId);
    url.searchParams.set('release_scope', target.scope);
    url.searchParams.set('release_instrument', target.instrumentId);
    if (target.report !== undefined) {
      if (!validReportTarget(target.report)) throw new Error('INVALID_RELEASE_REPORT_TARGET');
      url.searchParams.set('release_run', target.report.runId);
      url.searchParams.set('release_report', target.report.reportId);
    }
  } else {
    url.searchParams.set('market_strategy', 'ma-5-20');
    url.searchParams.set('market_instrument', target.instrumentId);
    url.searchParams.set('market_mode', target.scope);
    if (target.context !== undefined) url.searchParams.set('market_context', target.context);
  }
  return `${url.pathname}${url.search}`;
}

/** Same-release selection keeps the original return context; App owns history and scroll. */
export function releaseReportTargetUrl(
  target: Extract<StrategyTarget, { kind: 'release' }>,
  report: ReleaseReportTarget | null,
  baseHref = window.location.href,
): string | null {
  if (
    target.kind !== 'release' ||
    (target.report !== undefined && !validReportTarget(target.report)) ||
    (report !== null && !validReportTarget(report))
  )
    return null;
  let url: URL;
  try {
    url = new URL(baseHref);
  } catch {
    return null;
  }
  const current = parseStrategyTarget(url.search);
  if (
    current.kind !== 'release' ||
    current.releaseId !== target.releaseId ||
    current.scope !== target.scope ||
    current.instrumentId !== target.instrumentId
  )
    return null;
  for (const key of reportKeys) url.searchParams.delete(key);
  if (report !== null) {
    url.searchParams.set('release_run', report.runId);
    url.searchParams.set('release_report', report.reportId);
  }
  url.hash = '';
  return `${url.pathname}${url.search}`;
}

export function strategyReturnPage(search: string, kind: 'release' | 'market-rule') {
  const params = new URLSearchParams(search);
  const value = params.get(returnKey);
  return params.getAll(returnKey).length === 1 && returnPages.some((page) => page === value)
    ? (value as (typeof returnPages)[number])
    : kind === 'market-rule'
      ? 'market'
      : 'strategies';
}
