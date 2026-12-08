import { afterEach, describe, expect, it, vi } from 'vitest';
import { accountFixture } from '../execution/accounts.test-support';
import {
  comparisonRangeReport,
  comparisonReport,
  comparisonSummary,
} from '../execution/comparison.test-support';
import {
  getMarketExperimentDirectory,
  getMarketExperimentReports,
  getMarketExperimentSummary,
  MarketExperimentApiError,
  validateMarketExperimentDirectoryPages,
  validateMarketExperimentReportPages,
  type MarketExperimentChoice,
  type MarketExperimentDirectory,
  type MarketExperimentDirectoryOptions,
  type MarketExperimentReports,
  type MarketExperimentSummary,
  type MarketExperimentSummaryOptions,
} from './market-experiment-api';

const accountId = '11111111-1111-1111-1111-111111111111';
const releaseId = '22222222-2222-2222-2222-222222222222';
const account = accountFixture(accountId);
account.release_id = account.strategy_release.id = releaseId;
const base = { instrumentId: account.instrument_id, scope: 'fixture' as const };
const target = { ...base, accountId, releaseId };
const checkedAt = '2026-10-19T08:00:00.000001Z';
function choice(): MarketExperimentChoice {
  return {
    account_id: accountId,
    name: account.name,
    instrument_id: account.instrument_id,
    scope: 'fixture',
    currency: account.currency,
    created_at: account.created_at,
    archived: false,
    release_archived: false,
    release: structuredClone(account.strategy_release),
  };
}
function directory(): MarketExperimentDirectory {
  return {
    contract: 'market-experiment-directory/v1',
    ...{ scope: base.scope, instrument_id: base.instrumentId },
    include_archived: false,
    checked_at: checkedAt,
    simulation_enabled: false,
    items: [choice()],
    total_count: 1,
    context: 'directory-context',
    next_cursor: null,
  };
}
function summary(report = comparisonReport(account)): MarketExperimentSummary {
  return {
    contract: 'market-experiment-summary/v1',
    scope: base.scope,
    instrument_id: base.instrumentId,
    checked_at: checkedAt,
    account: {
      ...choice(),
      initial_cash: account.initial_cash,
      binding_hash: account.binding_hash,
      revision: account.revision!,
      state_hash: account.state_hash,
    },
    pair_id: report.pair_id,
    current_status: report.status === 'complete' ? 'ready' : 'incomplete',
    current_report_id: report.report_id,
    report_selection: 'current',
    report,
    max_drawdown: {
      basis: 'selected_report_points',
      strategy: report.status === 'complete' ? '0' : null,
      benchmark: report.status === 'complete' ? '0' : null,
      reasons: report.status === 'complete' ? [] : ['REPORT_POINTS_INCOMPLETE'],
    },
    missing_reason: null,
  };
}
function reports(): MarketExperimentReports {
  const { report_id, start_at, end_at, known_at, published_at, status } = comparisonReport(account);
  return {
    contract: 'market-experiment-reports/v1',
    scope: base.scope,
    instrument_id: base.instrumentId,
    checked_at: checkedAt,
    account_id: accountId,
    release_id: releaseId,
    pair_id: '1'.repeat(64),
    items: [{ report_id, start_at, end_at, known_at, published_at, status }],
    total_count: 1,
    context: 'reports-context',
    next_cursor: null,
  };
}
function respond(value: unknown, status = 200) {
  const fetch = vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    json: vi.fn().mockResolvedValue(value),
  });
  vi.stubGlobal('fetch', fetch);
  return fetch;
}
async function invalid(promise: Promise<unknown>, code = 'MARKET_EXPERIMENT_RESPONSE_INVALID') {
  await expect(promise).rejects.toMatchObject({ code });
}
afterEach(() => vi.unstubAllGlobals());

describe('closed market experiment directory', () => {
  it('reads only the requested instrument/scope with no-store and no automatic account selection', async () => {
    const value = directory();
    const fetch = respond(value);
    const signal = new AbortController().signal;
    expect(await getMarketExperimentDirectory(base, signal)).toEqual(value);
    const url = new URL(fetch.mock.calls[0][0], 'http://localhost');
    expect(url.pathname).toBe('/api/v1/market-experiments');
    expect(Object.fromEntries(url.searchParams)).toEqual({
      instrument_id: base.instrumentId,
      scope: 'fixture',
      include_archived: 'false',
      limit: '20',
    });
    expect(fetch.mock.calls[0][1]).toEqual({ cache: 'no-store', signal });
  });
  it('retains a genuine empty real directory without fabricating accounts or enabling simulation', async () => {
    const value = {
      ...directory(),
      scope: 'real',
      instrument_id: 'XSHG:510300',
      items: [],
      total_count: 0,
    };
    respond(value);
    expect(
      await getMarketExperimentDirectory({ scope: 'real', instrumentId: 'XSHG:510300' }),
    ).toEqual(value);
  });
  it('passes an explicit archive filter and accepts an archived release/account only then', async () => {
    const value = directory();
    value.include_archived = true;
    value.items[0].archived = value.items[0].release_archived = true;
    const fetch = respond(value);
    expect(await getMarketExperimentDirectory({ ...base, includeArchived: true })).toEqual(value);
    expect(
      new URL(fetch.mock.calls[0][0], 'http://localhost').searchParams.get('include_archived'),
    ).toBe('true');
  });
  it('preserves fixed pagination context and exact cursors on later pages', async () => {
    const value = directory();
    value.total_count = 30;
    const fetch = respond(value);
    expect(
      await getMarketExperimentDirectory({ ...base, context: value.context, cursor: 'next-page' }),
    ).toEqual(value);
    const params = new URL(fetch.mock.calls[0][0], 'http://localhost').searchParams;
    expect(params.get('context')).toBe(value.context);
    expect(params.get('cursor')).toBe('next-page');
  });
  it.each<(value: MarketExperimentDirectory) => void>([
    (v) => Object.assign(v, { extra: 'not-public' }),
    (v) => Reflect.deleteProperty(v, 'total_count'),
    (v) => Object.assign(v, { simulation_enabled: 0 }),
    (v) => Object.assign(v, { simulation_enabled: true }),
    (v) => Object.assign(v, { scope: 'real' }),
    (v) => {
      v.instrument_id = 'TEST:OTHER';
    },
    (v) => {
      v.checked_at = '2026-02-30T08:00:00Z';
    },
    (v) => {
      v.include_archived = true;
    },
    (v) => {
      v.total_count = 0;
    },
    (v) => {
      v.total_count = 2;
    },
    (v) => {
      v.total_count = 1.5;
    },
    (v) => {
      v.context = '';
    },
    (v) => {
      v.next_cursor = 'next-page';
    },
    (v) => {
      v.items.push(structuredClone(v.items[0]));
      v.total_count = 2;
    },
    (v) => Object.assign(v.items[0], { health: 'ready' }),
    (v) => {
      v.items[0].account_id = 'fixture-account';
    },
    (v) => {
      v.items[0].name = ' ';
    },
    (v) => {
      v.items[0].currency = 'cny';
    },
    (v) => {
      v.items[0].archived = true;
    },
    (v) => {
      v.items[0].release_archived = true;
    },
    (v) => Object.assign(v.items[0], { scope: 'real' }),
    (v) => {
      v.items[0].instrument_id = 'TEST:OTHER';
    },
    (v) => {
      v.items[0].created_at = '2026-11-20T08:00:00Z';
    },
    (v) => {
      v.items[0].release.published_at = '2026-09-21T00:00:00Z';
    },
    (v) => {
      v.items[0].release.id = 'fixed-ma-5-20';
    },
    (v) => Object.assign(v.items[0].release, { version: '1' }),
    (v) => Object.assign(v.items[0].release, { algorithm_id: 'best-return' }),
    (v) => {
      v.items[0].release.config_hash = 'x'.repeat(64);
    },
    (v) => Object.assign(v.items[0].release, { parameters: {} }),
  ])('rejects malformed directory/choice boundary %#', async (mutate) => {
    const value = directory();
    mutate(value);
    respond(value);
    await invalid(getMarketExperimentDirectory(base));
  });
  it('rejects a later page whose context changed or whose next cursor loops', async () => {
    respond(directory());
    await invalid(
      getMarketExperimentDirectory({ ...base, context: 'another-context', cursor: 'page-two' }),
    );
    const value = directory();
    value.next_cursor = 'page-two';
    value.total_count = 2;
    respond(value);
    await invalid(
      getMarketExperimentDirectory({
        ...base,
        limit: 1,
        context: value.context,
        cursor: 'page-two',
      }),
    );
  });
});

describe('one authoritative selected-account report', () => {
  it('returns server values and the frozen report without constructing financial metrics', async () => {
    const value = summary();
    value.max_drawdown.strategy = '0.12345678901234567890123456789012345678';
    const fetch = respond(value);
    expect(await getMarketExperimentSummary(target)).toEqual(value);
    const url = new URL(fetch.mock.calls[0][0], 'http://localhost');
    expect(url.pathname).toBe(`/api/v1/market-experiments/${accountId}`);
    expect(url.searchParams.get('release_id')).toBe(releaseId);
    expect(url.searchParams.has('report_id')).toBe(false);
  });
  it.each(['not_configured', 'waiting', 'pending', 'blocked'] as const)(
    'keeps unavailable %s distinct from zero return and last good history',
    async (state) => {
      const value = summary();
      value.report = null;
      value.current_status = state;
      value.current_report_id = null;
      if (state === 'not_configured') value.pair_id = null;
      value.max_drawdown = {
        basis: 'selected_report_points',
        strategy: null,
        benchmark: null,
        reasons: ['REPORT_UNAVAILABLE'],
      };
      value.missing_reason = {
        not_configured: 'BENCHMARK_NOT_CONFIGURED',
        waiting: 'COMPARISON_WAITING',
        pending: 'COMPARISON_PENDING',
        blocked: 'COMPARISON_BLOCKED',
      }[state] as MarketExperimentSummary['missing_reason'];
      respond(value);
      expect(await getMarketExperimentSummary(target)).toEqual(value);
    },
  );
  it('reads an explicit frozen report while current status is pending, not falsely current', async () => {
    const value = summary();
    value.current_status = 'pending';
    value.current_report_id = null;
    value.report_selection = 'fixed';
    respond(value);
    expect(
      await getMarketExperimentSummary({ ...target, reportId: value.report!.report_id }),
    ).toEqual(value);
  });
  it('accepts an explicitly selected historical ID different from the current report ID', async () => {
    const value = summary();
    value.current_report_id = 'b'.repeat(64);
    value.report_selection = 'fixed';
    respond(value);
    expect(
      await getMarketExperimentSummary({ ...target, reportId: value.report!.report_id }),
    ).toEqual(value);
  });
  it.each(['middle_gap', 'end_gap'] as const)(
    'keeps %s nulls and invalid drawdown honest',
    async (kind) => {
      const value = summary(comparisonReport(account, { kind }));
      respond(value);
      expect(await getMarketExperimentSummary(target)).toEqual(value);
    },
  );
  it('binds a range to explicit fixed ID, complete source points and exact microsecond endpoints', async () => {
    const full = comparisonReport(account);
    const range = { start_at: full.points[1].as_of, end_at: full.end_at };
    const value = summary(comparisonRangeReport(full, range));
    value.report_selection = 'fixed';
    const fetch = respond(value);
    expect(
      await getMarketExperimentSummary(
        { ...target, reportId: full.report_id, range },
        undefined,
        full,
      ),
    ).toEqual(value);
    const params = new URL(fetch.mock.calls[0][0], 'http://localhost').searchParams;
    expect(params.get('start_at')).toBe(range.start_at);
    expect(params.get('end_at')).toBe(range.end_at);
    expect(value.report!.summary.strategy.period_return).not.toBe(
      value.report!.summary.strategy.cumulative_return,
    );
    expect(value.report!.summary.strategy.period_fees).not.toBe(
      value.report!.summary.strategy.cumulative_fees,
    );
  });
  it('allows a same-point range but marks zero initial NAV drawdown unknown', async () => {
    const full = comparisonReport(account);
    const point = full.points[1];
    point.strategy.nav = '0';
    point.strategy.equity = '0';
    point.strategy.cumulative_return = '-1';
    full.summary = comparisonSummary(full.points);
    const range = { start_at: point.as_of, end_at: point.as_of };
    const value = summary(comparisonRangeReport(full, range));
    value.report_selection = 'fixed';
    value.max_drawdown = {
      basis: 'selected_report_points',
      strategy: null,
      benchmark: null,
      reasons: ['REPORT_INITIAL_NAV_INVALID'],
    };
    respond(value);
    expect(
      await getMarketExperimentSummary(
        { ...target, reportId: full.report_id, range },
        undefined,
        full,
      ),
    ).toEqual(value);
  });
  it('allows a complete selected range while its full current report is incomplete', async () => {
    const full = comparisonReport(account, { kind: 'end_gap' });
    const range = { start_at: full.start_at, end_at: full.points[1].as_of };
    const value = summary(comparisonRangeReport(full, range));
    value.report_selection = 'fixed';
    value.current_status = 'incomplete';
    respond(value);
    expect(
      await getMarketExperimentSummary(
        { ...target, reportId: full.report_id, range },
        undefined,
        full,
      ),
    ).toEqual(value);
  });
  it.each<(value: MarketExperimentSummary) => void>([
    (v) => Object.assign(v, { source_secret: 'never-public' }),
    (v) => {
      v.account.account_id = releaseId;
    },
    (v) => {
      v.account.release.id = accountId;
    },
    (v) => {
      v.account.binding_hash = 'invalid';
    },
    (v) => {
      v.account.state_hash = '';
    },
    (v) => {
      v.account.initial_cash = '0';
    },
    (v) => Object.assign(v.account, { revision: '3' }),
    (v) => {
      v.account.revision = 2;
    },
    (v) => {
      v.account.currency = 'USD';
    },
    (v) => {
      v.pair_id = 'f'.repeat(64);
    },
    (v) => {
      v.pair_id = null;
    },
    (v) => {
      v.current_report_id = null;
    },
    (v) => {
      v.current_report_id = 'b'.repeat(64);
    },
    (v) => {
      v.current_status = 'incomplete';
    },
    (v) => {
      v.current_status = 'not_configured';
    },
    (v) => {
      v.report_selection = 'fixed';
    },
    (v) => {
      v.missing_reason = 'COMPARISON_PENDING';
    },
    (v) => {
      v.checked_at = '2026-09-23T08:00:00Z';
    },
    (v) => Object.assign(v.max_drawdown, { basis: 'intraday' }),
    (v) => Object.assign(v.max_drawdown, { strategy: 0 }),
    (v) => {
      v.max_drawdown.strategy = '-0.1';
    },
    (v) => {
      v.max_drawdown.strategy = '1.0001';
    },
    (v) => {
      v.max_drawdown.strategy = '1.00000000000000000000000000000000000001';
    },
    (v) => {
      v.max_drawdown.strategy = null;
    },
    (v) => {
      v.max_drawdown.reasons = ['REPORT_POINTS_INCOMPLETE'];
    },
    (v) => Object.assign(v.max_drawdown, { arbitrary: false }),
    (v) => Object.assign(v.report!, { extra: 'forbidden' }),
    (v) => Object.assign(v.report!.points[0], { extra: 'forbidden' }),
    (v) => Object.assign(v.report!.points[1].strategy, { extra: 'forbidden' }),
    (v) => Object.assign(v.report!.summary, { extra: 'forbidden' }),
    (v) => Object.assign(v.report!.summary.strategy, { extra: 'forbidden' }),
    (v) => {
      v.report!.summary.strategy.end_nav = '2';
    },
    (v) => {
      v.report!.data_mode = 'fixture';
      v.scope = 'real';
    },
  ])('rejects malformed summary/current/fixed boundary %#', async (mutate) => {
    const value = summary();
    mutate(value);
    respond(value);
    await invalid(getMarketExperimentSummary(target));
  });
  it('rejects missing-report values masquerading as ready or carrying a zero drawdown', async () => {
    const value = summary();
    value.report = null;
    respond(value);
    await invalid(getMarketExperimentSummary(target));
    value.current_status = 'waiting';
    value.current_report_id = null;
    value.missing_reason = 'COMPARISON_WAITING';
    value.max_drawdown.reasons = ['REPORT_UNAVAILABLE'];
    respond(value);
    await invalid(getMarketExperimentSummary(target));
  });
  it('rejects fabricated drawdown from an incomplete point set', async () => {
    const value = summary(comparisonReport(account, { kind: 'middle_gap' }));
    value.max_drawdown = {
      basis: 'selected_report_points',
      strategy: '0',
      benchmark: '0',
      reasons: [],
    };
    respond(value);
    await invalid(getMarketExperimentSummary(target));
  });
  it('rejects a mismatching, rebased or trimmed range despite plausible endpoint summary', async () => {
    const full = comparisonReport(account);
    const range = { start_at: full.start_at, end_at: full.end_at };
    const value = summary(comparisonRangeReport(full, range));
    value.report_selection = 'fixed';
    value.report!.points.splice(1, 1);
    value.report!.summary = comparisonSummary(value.report!.points);
    respond(value);
    await invalid(
      getMarketExperimentSummary({ ...target, reportId: full.report_id, range }, undefined, full),
    );
  });
});

describe('fixed report directory references', () => {
  it('reads metadata only, without treating the latest item as current or numerical performance', async () => {
    const value = reports();
    const fetch = respond(value);
    expect(await getMarketExperimentReports(target)).toEqual(value);
    expect(new URL(fetch.mock.calls[0][0], 'http://localhost').pathname).toBe(
      `/api/v1/market-experiments/${accountId}/reports`,
    );
  });
  it('accepts an unconfigured pair only as an empty report directory', async () => {
    const value = reports();
    value.pair_id = null;
    value.items = [];
    value.total_count = 0;
    respond(value);
    expect(await getMarketExperimentReports(target)).toEqual(value);
  });
  it.each<(value: MarketExperimentReports) => void>([
    (v) => Object.assign(v, { latest_report_id: v.items[0].report_id }),
    (v) => {
      v.account_id = releaseId;
    },
    (v) => {
      v.release_id = accountId;
    },
    (v) => {
      v.pair_id = null;
    },
    (v) => {
      v.total_count = 0;
    },
    (v) => {
      v.items.push(structuredClone(v.items[0]));
      v.total_count = 2;
    },
    (v) => {
      v.items[0].report_id = 'wrong';
    },
    (v) => Object.assign(v.items[0], { sequence: 1 }),
    (v) => Object.assign(v.items[0], { status: 'ready' }),
    (v) => {
      v.items[0].start_at = '2026-09-24T00:00:00Z';
    },
    (v) => {
      v.items[0].end_at = '2026-09-24T00:00:00Z';
    },
    (v) => {
      v.items[0].known_at = '2026-09-23T08:00:02Z';
    },
    (v) => {
      v.items[0].published_at = '2026-10-20T08:00:00Z';
    },
  ])('rejects malformed report reference %#', async (mutate) => {
    const value = reports();
    mutate(value);
    respond(value);
    await invalid(getMarketExperimentReports(target));
  });
});

describe('request isolation, failure and cancellation', () => {
  it.each<Partial<MarketExperimentDirectoryOptions>>([
    { scope: 'real' },
    { instrumentId: 'XSHG:510300' },
    { instrumentId: '../TEST:X' },
    { limit: 0 },
    { limit: 21 },
    { limit: 1.5 },
    { context: '' },
    { cursor: 'next' },
    { context: 'a'.repeat(2049) },
    { context: 'space invalid' },
    { includeArchived: 'true' as unknown as boolean },
  ])('rejects malformed base/page options before fetching %#', async (patch) => {
    const fetch = respond(directory());
    await invalid(
      getMarketExperimentDirectory({ ...base, ...patch }),
      'MARKET_EXPERIMENT_OPTIONS_INVALID',
    );
    expect(fetch).not.toHaveBeenCalled();
  });
  it.each<Partial<MarketExperimentSummaryOptions>>([
    { accountId: 'not-uuid' },
    { releaseId: 'ma-5-20' },
    { reportId: 'latest' },
    { range: { start_at: 'bad', end_at: 'bad' } },
    {
      reportId: 'a'.repeat(64),
      range: { start_at: '2026-09-23T07:00:00.000001Z', end_at: '2026-09-21T07:00:00.000001Z' },
    },
  ])('rejects malformed account/report/range options before fetching %#', async (patch) => {
    const fetch = respond(summary());
    await invalid(
      getMarketExperimentSummary({ ...target, ...patch }),
      'MARKET_EXPERIMENT_OPTIONS_INVALID',
    );
    expect(fetch).not.toHaveBeenCalled();
  });
  it('requires both an explicit report and a complete source report for ranges', async () => {
    const full = comparisonReport(account);
    const range = { start_at: full.start_at, end_at: full.end_at };
    const fetch = respond(summary());
    await invalid(
      getMarketExperimentSummary({ ...target, range }, undefined, full),
      'MARKET_EXPERIMENT_OPTIONS_INVALID',
    );
    await invalid(
      getMarketExperimentSummary({ ...target, reportId: full.report_id, range }),
      'MARKET_EXPERIMENT_OPTIONS_INVALID',
    );
    await invalid(
      getMarketExperimentSummary(
        {
          ...target,
          reportId: full.report_id,
          range: { ...range, start_at: '2026-09-21T07:00:00Z' },
        },
        undefined,
        full,
      ),
      'MARKET_EXPERIMENT_OPTIONS_INVALID',
    );
    expect(fetch).not.toHaveBeenCalled();
  });
  it.each([403, 404, 409, 503])(
    'keeps HTTP %i authoritative without reading a private/malformed body',
    async (status) => {
      const json = vi.fn().mockRejectedValue(new Error('PRIVATE database url'));
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status, json }));
      await expect(getMarketExperimentSummary(target)).rejects.toEqual(
        new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED', status),
      );
      expect(json).not.toHaveBeenCalled();
    },
  );
  it('turns broken JSON into a controlled invalid-response error without leaking payload details', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: vi.fn().mockRejectedValue(new Error('PRIVATE')),
      }),
    );
    await invalid(getMarketExperimentDirectory(base));
  });
  it('turns transport exceptions into a controlled status-0 request failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('PRIVATE')));
    await expect(getMarketExperimentDirectory(base)).rejects.toMatchObject({
      code: 'MARKET_EXPERIMENT_REQUEST_FAILED',
      status: 0,
      message: 'MARKET_EXPERIMENT_REQUEST_FAILED',
    });
  });
  it('does not issue a fetch when already aborted', async () => {
    const controller = new AbortController();
    controller.abort();
    const fetch = respond(directory());
    await expect(getMarketExperimentDirectory(base, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetch).not.toHaveBeenCalled();
  });
  it.each(['fetch', 'json'] as const)(
    'ignores late %s completion after cancellation',
    async (phase) => {
      const controller = new AbortController();
      let release!: (value: unknown) => void;
      const pending = new Promise((resolve) => {
        release = resolve;
      });
      vi.stubGlobal(
        'fetch',
        phase === 'fetch'
          ? vi.fn().mockReturnValue(pending)
          : vi.fn().mockResolvedValue({ ok: true, json: () => pending }),
      );
      const request = getMarketExperimentDirectory(base, controller.signal);
      await Promise.resolve();
      controller.abort();
      release(phase === 'fetch' ? { ok: true, json: () => directory() } : directory());
      await expect(request).rejects.toMatchObject({ name: 'AbortError' });
    },
  );
  it('preserves an explicit AbortError even when the transport did not set signal state', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('aborted', 'AbortError')));
    await expect(getMarketExperimentDirectory(base)).rejects.toMatchObject({ name: 'AbortError' });
  });
});

describe('cross-page fixed reference membership', () => {
  function directoryPages(): MarketExperimentDirectory[] {
    const first = directory(),
      second = directory();
    first.items[0].account_id = 'ffffffff-ffff-ffff-ffff-ffffffffffff';
    first.total_count = second.total_count = 2;
    first.next_cursor = 'page-two';
    return [first, second];
  }
  function reportPages(): MarketExperimentReports[] {
    const first = reports(),
      second = reports();
    first.items[0].report_id = 'b'.repeat(64);
    first.total_count = second.total_count = 2;
    first.next_cursor = 'page-two';
    return [first, second];
  }
  it('accepts an incomplete loaded prefix, the complete fixed set and an empty directory', () => {
    const pages = directoryPages();
    expect(() => validateMarketExperimentDirectoryPages(pages.slice(0, 1))).not.toThrow();
    expect(() => validateMarketExperimentDirectoryPages(pages)).not.toThrow();
    const empty = directory();
    empty.items = [];
    empty.total_count = 0;
    expect(() => validateMarketExperimentDirectoryPages([empty])).not.toThrow();
    expect(() => validateMarketExperimentDirectoryPages([])).not.toThrow();
  });
  it('accepts report sequence references without imposing a public timestamp ordering', () => {
    const pages = reportPages();
    pages[0].items[0].published_at = '2026-09-23T08:00:00Z';
    expect(() => validateMarketExperimentReportPages(pages.slice(0, 1))).not.toThrow();
    expect(() => validateMarketExperimentReportPages(pages)).not.toThrow();
    expect(() => validateMarketExperimentReportPages([])).not.toThrow();
  });
  it.each<(pages: MarketExperimentDirectory[]) => void>([
    (pages) => {
      pages[1].context = 'different';
    },
    (pages) => {
      pages[1].total_count = 3;
    },
    (pages) => {
      pages[1].items[0].account_id = pages[0].items[0].account_id;
    },
    (pages) => {
      pages[0].total_count = pages[1].total_count = 1;
    },
    (pages) => {
      pages[0].total_count = pages[1].total_count = 3;
    },
    (pages) => {
      pages[0].next_cursor = null;
    },
    (pages) => {
      pages[1].next_cursor = 'page-two';
      pages[0].total_count = pages[1].total_count = 3;
    },
    (pages) => {
      pages[1].items = [];
    },
    (pages) => {
      pages[1].scope = 'real';
    },
    (pages) => {
      pages[1].include_archived = true;
    },
    (pages) => {
      pages[1].instrument_id = 'TEST:OTHER';
    },
    (pages) => {
      pages[1].items[0].created_at = '2026-09-20T08:00:00.000001Z';
    },
    (pages) => {
      pages[0].items[0].account_id = '00000000-0000-0000-0000-000000000000';
    },
  ])('rejects individually plausible but incompatible directory pages %#', (mutate) => {
    const pages = directoryPages();
    mutate(pages);
    expect(() => validateMarketExperimentDirectoryPages(pages)).toThrowError(
      MarketExperimentApiError,
    );
    try {
      validateMarketExperimentDirectoryPages(pages);
    } catch (error) {
      expect(error).toMatchObject({ code: 'MARKET_EXPERIMENT_RESPONSE_INVALID', status: 502 });
    }
  });
  it.each<(pages: MarketExperimentReports[]) => void>([
    (pages) => {
      pages[1].items[0].report_id = pages[0].items[0].report_id;
    },
    (pages) => {
      pages[1].context = 'different';
    },
    (pages) => {
      pages[1].total_count = 3;
    },
    (pages) => {
      pages[1].pair_id = 'f'.repeat(64);
    },
    (pages) => {
      pages[1].release_id = accountId;
    },
    (pages) => {
      pages[1].account_id = releaseId;
    },
    (pages) => {
      pages[0].next_cursor = null;
    },
  ])('rejects incompatible or duplicate report pages %#', (mutate) => {
    const pages = reportPages();
    mutate(pages);
    expect(() => validateMarketExperimentReportPages(pages)).toThrowError(MarketExperimentApiError);
  });
});
