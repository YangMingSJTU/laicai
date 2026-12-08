import { describe, expect, it } from 'vitest';
import {
  clearStrategyFocus,
  parseStrategyTarget,
  strategyTargetUrl,
  strategyWorkspaceUrl,
  strategyReturnPage,
  releaseReportTargetUrl,
  validMarketStrategyContext,
  type ReleaseReportTarget,
  type StrategyTarget,
} from './strategy-links';
const release: StrategyTarget = {
  kind: 'release',
  releaseId: '11111111-1111-4111-8111-111111111111',
  instrumentId: 'TEST:ACCOUNT',
  scope: 'fixture',
};
const market: StrategyTarget = {
  kind: 'market-rule',
  instrumentId: 'XSHG:510300',
  scope: 'real',
  context: `v1:${'a'.repeat(64)}:${'b'.repeat(64)}:8`,
};
const report: ReleaseReportTarget = {
  runId: '33333333-3333-4333-8333-333333333333',
  reportId: 'a'.repeat(64),
};
const search = (target: StrategyTarget) =>
  new URL(strategyTargetUrl(target, 'http://127.0.0.1:5173/'), 'http://127.0.0.1:5173').search;
describe('exact strategy destinations', () => {
  it.each([release, market, { ...market, context: undefined }])(
    'roundtrips $kind without selecting latest',
    (target) =>
      expect(parseStrategyTarget(search(target))).toEqual(
        target.kind === 'market-rule' && target.context === undefined
          ? { kind: 'market-rule', instrumentId: target.instrumentId, scope: target.scope }
          : target,
      ),
  );
  it.each(['', '?page=market', '?page=strategies&prediction_release=old'])(
    'does not invent focus for %s',
    (value) => expect(parseStrategyTarget(value)).toEqual({ kind: 'none' }),
  );
  it.each([
    '?page=strategies&release=11111111-1111-4111-8111-111111111111',
    `${search(release)}&release_scope=fixture`,
    `${search(release)}&page=strategies`,
    `${search(release)}&prediction_release=other`,
    `${search(release)}&market_strategy=ma-5-20`,
    `${search(release)}&strategy_from=simulation`,
    search(release).replace(
      'strategy_from=strategies',
      'strategy_from=https%3A%2F%2Fexternal.invalid',
    ),
    search(release).replace('release_scope=fixture', 'release_scope=real'),
    search(release).replace('release_scope=fixture', 'release_scope=demo'),
    search(release).replace('release=11111111', 'release=ABC11111'),
    search(release).replace('TEST%3AACCOUNT', 'XSHG%3A510300'),
    search(release).replace('page=strategies', 'page=market'),
    `${search(market)}&market_context=another`,
    search(market).replace('market_strategy=ma-5-20', 'market_strategy=dual-ma'),
    search(market).replace('XSHG%3A510300', 'TEST%3AOTHER'),
    search({ ...market, context: '' }),
    search({ ...market, context: 'opaque:old' }),
    '?page=strategies&market_mode=fixture',
    '?page=strategies&release_instrument=TEST%3AA',
  ])('rejects incomplete/ambiguous/mixed target %s', (value) =>
    expect(parseStrategyTarget(value)).toEqual({ kind: 'invalid' }),
  );
  it.each(['0', '9223372036854775808', '10000000000000000000', '-1', '1.5', '01'])(
    'rejects invalid watermark %s',
    (watermark) =>
      expect(validMarketStrategyContext(`v1:${'a'.repeat(64)}:none:${watermark}`)).toBe(false),
  );
  it('preserves account and market context while replacing stale focus and removing hashes', () => {
    const base =
      'http://127.0.0.1:5173/?page=simulation&account=account-a&include_archived=1&accounts_context=pinned&prediction_release=old#orders';
    const url = new URL(strategyTargetUrl(release, base), base);
    expect(url.searchParams.get('account')).toBe('account-a');
    expect(url.searchParams.get('include_archived')).toBe('1');
    expect(url.searchParams.get('accounts_context')).toBe('pinned');
    expect(url.searchParams.has('prediction_release')).toBe(false);
    expect(url.hash).toBe('');
    const ordinary = new URL(strategyWorkspaceUrl(url.href), base);
    expect(ordinary.searchParams.get('account')).toBe('account-a');
    expect(ordinary.searchParams.has('release')).toBe(false);
    expect(parseStrategyTarget(ordinary.search)).toEqual({ kind: 'none' });
  });
  it('ordinary navigation clears every focus namespace', () => {
    const params = new URLSearchParams(
      `${search(release)}&market_context=old&prediction_mode=real`,
    );
    clearStrategyFocus(params);
    expect([...params.keys()]).toEqual(['page']);
  });
  it('does not infer return destination from latent account parameters', () => {
    const base = 'http://127.0.0.1:5173/?page=market&account=old-account';
    const url = new URL(strategyTargetUrl(market, base), base);
    expect(strategyReturnPage(url.search, 'market-rule')).toBe('market');
    expect(strategyReturnPage('?account=old-account', 'market-rule')).toBe('market');
    expect(strategyReturnPage('?account=old-account', 'release')).toBe('strategies');
  });
});

describe('exact release report selection URLs', () => {
  const pair = `release_run=${report.runId}&release_report=${report.reportId}`;
  const origin = 'http://127.0.0.1:5173';
  const selected = { ...release, report };

  it.each([selected, { ...selected, instrumentId: 'XSHG:510300', scope: 'real' as const }])(
    'roundtrips the full $scope release/run/report identity',
    (target) => {
      expect(parseStrategyTarget(search(target))).toEqual(target);
    },
  );

  it.each([
    '?release_run=' + report.runId,
    '?release_report=' + report.reportId,
    `?page=strategies&${pair}`,
    `?page=market&${pair}`,
    search(release) + '&release_run=' + report.runId,
    search(release) + '&release_report=' + report.reportId,
    search(release) + '&release_run=&release_report=' + report.reportId,
    search(release) + '&release_run=' + report.runId + '&release_report=',
    search(release) + '&release_run=not-a-uuid&release_report=' + report.reportId,
    search(release) +
      '&release_run=AAAAAAAA-3333-4333-8333-333333333333&release_report=' +
      report.reportId,
    search(release) + '&release_run=%20' + report.runId + '&release_report=' + report.reportId,
    search(release) + '&release_run=' + report.runId + '&release_report=' + 'A'.repeat(64),
    search(release) + '&release_run=' + report.runId + '&release_report=' + 'a'.repeat(63),
    search(release) + '&release_run=' + report.runId + '&release_report=' + 'a'.repeat(65),
    search(release) + '&release_run=' + report.runId + '&release_report=%20' + report.reportId,
    search(selected) + '&release_run=' + report.runId,
    search(selected) + '&release_report=' + report.reportId,
    search(selected) + '&release_run=',
    search(selected) + '&release_report=',
    search(selected) + '&prediction_release=other',
    search(selected) + '&prediction_scope=formal',
    search(selected) + '&prediction_mode=fixture',
    search(selected) + '&market_strategy=ma-5-20',
    search(market) + '&' + pair,
  ])('rejects incomplete, ambiguous or cross-family report selection %s', (value) => {
    expect(parseStrategyTarget(value)).toEqual({ kind: 'invalid' });
  });

  it('does not attach an undefined report or inherit the previous report on a normal target', () => {
    const base = origin + '/?' + pair + '&page=strategies';
    for (const target of [release, { ...release, report: undefined }, market]) {
      const url = new URL(strategyTargetUrl(target, base), origin);
      expect(url.searchParams.has('release_run')).toBe(false);
      expect(url.searchParams.has('release_report')).toBe(false);
      expect(parseStrategyTarget(url.search)).toEqual(target.kind === 'release' ? release : market);
    }
  });

  it('clears the pair together with every focus namespace without deleting foreign context', () => {
    const params = new URLSearchParams(search(selected) + '&account=original&include_archived=1');
    clearStrategyFocus(params);
    expect([...params]).toEqual([
      ['page', 'strategies'],
      ['account', 'original'],
      ['include_archived', '1'],
    ]);
    const ordinary = new URL(
      strategyWorkspaceUrl(origin + '/?' + pair + '&page=strategies'),
      origin,
    );
    expect(parseStrategyTarget(ordinary.search)).toEqual({ kind: 'none' });
    expect(ordinary.searchParams.has('release_run')).toBe(false);
    expect(ordinary.searchParams.has('release_report')).toBe(false);
  });

  it.each(['simulation', 'market', 'strategies', null])(
    'selects and collapses a report while preserving the original return source %s',
    (from) => {
      const original = new URL(origin + '/' + search(release));
      if (from === null) original.searchParams.delete('strategy_from');
      else original.searchParams.set('strategy_from', from);
      original.searchParams.set('account', 'original-account');
      original.searchParams.set('accounts_context', 'exact:old context');
      original.searchParams.set('include_archived', '1');
      original.hash = '#original-reading-position';
      const before = original.href;
      const href = releaseReportTargetUrl(release, report, before);
      expect(href).not.toBeNull();
      const chosen = new URL(href!, origin);
      expect(parseStrategyTarget(chosen.search)).toEqual(selected);
      expect(chosen.searchParams.get('strategy_from')).toBe(from);
      expect(chosen.hash).toBe('');
      expect(original.href).toBe(before);
      for (const key of ['account', 'accounts_context', 'include_archived'])
        expect(chosen.searchParams.get(key)).toBe(original.searchParams.get(key));
      const next = { runId: '44444444-4444-4444-8444-444444444444', reportId: 'b'.repeat(64) };
      const switched = new URL(releaseReportTargetUrl(selected, next, chosen.href)!, origin);
      expect(parseStrategyTarget(switched.search)).toEqual({ ...release, report: next });
      expect(switched.searchParams.get('strategy_from')).toBe(from);
      expect(switched.searchParams.getAll('release_run')).toEqual([next.runId]);
      expect(switched.searchParams.getAll('release_report')).toEqual([next.reportId]);
      const collapsed = new URL(releaseReportTargetUrl(selected, null, switched.href)!, origin);
      expect(parseStrategyTarget(collapsed.search)).toEqual(release);
      expect(collapsed.searchParams.get('strategy_from')).toBe(from);
      expect(collapsed.searchParams.get('accounts_context')).toBe('exact:old context');
      expect(collapsed.searchParams.has('release_run')).toBe(false);
      expect(collapsed.searchParams.has('release_report')).toBe(false);
      expect(strategyReturnPage(collapsed.search, 'release')).toBe(from ?? 'strategies');
    },
  );

  it.each([
    '',
    'not-an-absolute-url',
    origin + '/?page=strategies',
    origin + '/?page=simulation',
    origin + '/' + search(market),
    origin + '/' + search({ ...release, releaseId: report.runId }),
    origin + '/' + search({ ...release, instrumentId: 'TEST:OTHER' }),
    origin + '/' + search({ ...release, instrumentId: 'XSHG:510300', scope: 'real' }),
    origin + '/' + search(selected) + '&release_report=duplicate',
    origin + '/' + search(release) + '&strategy_from=external',
    origin + '/' + search(release) + '&prediction_scope=formal',
  ])('does not manufacture an admitted release from a mismatched base %s', (base) => {
    expect(releaseReportTargetUrl(release, report, base)).toBeNull();
    expect(releaseReportTargetUrl(release, null, base)).toBeNull();
  });

  it.each([
    {},
    [],
    { runId: report.runId },
    { reportId: report.reportId },
    { ...report, runId: 'bad' },
    { ...report, reportId: 'A'.repeat(64) },
    { ...report, reportId: '' },
    { ...report, extra: 'unknown' },
    'not-a-report',
    undefined,
  ])('rejects invalid runtime report input rather than silently dropping it: %j', (value) => {
    const unsafe = value as ReleaseReportTarget;
    const base = origin + '/' + search(release);
    expect(releaseReportTargetUrl(release, unsafe, base)).toBeNull();
    expect(releaseReportTargetUrl({ ...release, report: unsafe }, null, base)).toBe(
      value === undefined ? releaseReportTargetUrl(release, null, base) : null,
    );
    if (value !== undefined)
      expect(() => strategyTargetUrl({ ...release, report: unsafe }, origin)).toThrow(
        'INVALID_RELEASE_REPORT_TARGET',
      );
  });

  it('returns only an application-relative URL and preserves the base pathname', () => {
    const base = 'https://example.invalid/app/' + search(release);
    const chosen = releaseReportTargetUrl(release, report, base);
    expect(chosen?.startsWith('/app/?')).toBe(true);
    expect(chosen).not.toContain('https://');
    expect(parseStrategyTarget(new URL(chosen!, origin).search)).toEqual(selected);
  });
});
