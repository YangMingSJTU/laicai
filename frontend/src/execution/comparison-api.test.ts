import { afterEach, describe, expect, it, vi } from 'vitest';
import { accountFixture } from './accounts.test-support';
import {
  ComparisonApiError,
  comparisonError,
  getComparisonExport,
  getComparisonReport,
  getComparisonReports,
  initialComparisonPage,
  parseComparisonReport,
  parseComparisonReports,
  type ComparisonReport,
  type ComparisonReports,
} from './comparison-api';
import {
  comparisonExportDocument,
  comparisonExportHeaders,
  comparisonHistory,
  comparisonPairId,
  comparisonRangeReport,
  comparisonReport,
  comparisonService,
  comparisonSummary,
} from './comparison.test-support';

afterEach(() => vi.unstubAllGlobals());
const account = accountFixture(),
  pairId = comparisonPairId;
const parse = (value: unknown) => parseComparisonReport(value, account, 'fixture', pairId);
const history = (value: unknown) => parseComparisonReports(value, account, 'fixture', pairId);
const updateSummary = (report: ComparisonReport) => {
  report.summary = comparisonSummary(report.points);
  report.status = report.summary.status;
  report.reasons = report.summary.reasons;
  return report;
};
const respond = (value: unknown, init?: ResponseInit) => {
  const fetch = vi.fn<typeof globalThis.fetch>(
    async () =>
      new Response(JSON.stringify(value), {
        headers: { 'Content-Type': 'application/json' },
        ...init,
      }),
  );
  vi.stubGlobal('fetch', fetch);
  return fetch;
};
describe('fixed paired comparison report', () => {
  it.each(['complete', 'middle_gap', 'end_gap'] as const)(
    'accepts honest %s and preserves decimals',
    (kind) => {
      const report = comparisonReport(account, { kind });
      expect(parse(report)).toBe(report);
      expect(report.points[0].strategy.nav).toBe('1');
    },
  );
  it('keeps valid endpoint returns despite an incomplete interior point', () => {
    const report = parse(comparisonReport(account, { kind: 'middle_gap' }));
    expect(report.status).toBe('incomplete');
    expect(report.points[2].strategy.nav).toBeNull();
    expect(report.summary.strategy.period_return).toBe('0.06');
    expect(report.summary.benchmark.period_return).toBe('0.08');
    expect(report.summary.excess_return).toBe('-0.02');
  });
  it('keeps known financial amounts but does not invent returns for missing endpoint', () => {
    const report = parse(comparisonReport(account, { kind: 'end_gap' }));
    expect(report.summary.strategy.end_equity).toBe('106000');
    expect(report.summary.strategy.period_return).toBeNull();
    expect(report.summary.benchmark.end_equity).toBeNull();
    expect(report.summary.excess_return).toBeNull();
  });
  it.each([
    ['contract', 'other'],
    ['pair_id', 'f'.repeat(64)],
    ['currency', 'USD'],
    ['data_mode', 'real'],
    ['report_id', 'unknown'],
    ['status', 'ready'],
    ['start_at', '2026-09-19T08:00:00Z'],
    ['known_at', '2026-09-23T06:59:59.999999Z'],
    ['published_at', '2026-09-23T08:00:00Z'],
    ['known_at', '2026-02-30T08:00:00Z'],
    ['known_at', '2026-09-23T08:00:00+08:00'],
    ['known_at', '2026-09-23T08:00:00'],
    ['known_at', '2026-09-23T08:00:00.1234567Z'],
    ['points', []],
    ['points', null],
    ['reasons', ['bad-code']],
  ])('rejects invalid report metadata %s', (field, value) => {
    expect(() => parse({ ...comparisonReport(), [field]: value })).toThrow(
      'COMPARISON_RESPONSE_INVALID',
    );
  });
  it('rejects real scope and fixture identity masquerades', () => {
    const value = comparisonReport();
    expect(() => parseComparisonReport(value, account, 'real', pairId)).toThrow();
    expect(() =>
      parseComparisonReport(value, { ...account, instrument_id: 'SSE:600000' }, 'fixture', pairId),
    ).toThrow();
    expect(() =>
      parseComparisonReport(value, { ...account, data_mode: 'real' }, 'fixture', pairId),
    ).toThrow();
    expect(() => parseComparisonReport(value, account, 'fixture', 'bad-pair')).toThrow();
  });
  it.each([
    (v: ComparisonReport) => {
      v.points[1].as_of = v.points[0].as_of;
    },
    (v: ComparisonReport) => {
      v.points.reverse();
    },
    (v: ComparisonReport) => {
      v.points[1].kind = 'inception';
    },
    (v: ComparisonReport) => {
      v.points[0].strategy.nav = '2';
    },
    (v: ComparisonReport) => {
      v.points[0].strategy.equity = '99999';
    },
    (v: ComparisonReport) => {
      v.points[0].benchmark.fees = '1';
    },
    (v: ComparisonReport) => {
      v.points[1].strategy.valuation_report_id = null;
    },
    (v: ComparisonReport) => {
      v.points[1].strategy.account_revision = -1;
    },
    (v: ComparisonReport) => {
      v.points[2].strategy.account_revision = 0;
    },
    (v: ComparisonReport) => {
      v.points[1].strategy.nav = null;
    },
    (v: ComparisonReport) => {
      v.points[1].strategy.cumulative_return = null;
    },
    (v: ComparisonReport) => {
      v.points[1].strategy.status = 'incomplete';
    },
    (v: ComparisonReport) => {
      v.points[1].comparable = false;
    },
    (v: ComparisonReport) => {
      v.points[1].reasons = ['PRICE_MISSING'];
    },
    (v: ComparisonReport) => {
      v.summary.strategy.end_equity = '99999';
    },
    (v: ComparisonReport) => {
      v.summary.strategy.end_nav = '2';
    },
    (v: ComparisonReport) => {
      v.summary.strategy.cumulative_return = '0';
    },
    (v: ComparisonReport) => {
      v.summary.strategy.cumulative_fees = '0';
    },
    (v: ComparisonReport) => {
      v.summary.strategy.cumulative_dividend_tax_paid = '0';
    },
    (v: ComparisonReport) => {
      v.summary.point_count = 3;
    },
    (v: ComparisonReport) => {
      v.summary.comparable_points = 3;
    },
    (v: ComparisonReport) => {
      v.summary.end_at = v.start_at;
    },
    (v: ComparisonReport) => {
      v.summary.excess_return = null;
    },
    (v: ComparisonReport) => {
      v.summary.strategy.period_return = null;
    },
    (v: ComparisonReport) => {
      v.summary.strategy.period_fees = null;
    },
  ])('rejects malformed point/summary boundary %#', (mutate) => {
    const report = comparisonReport();
    mutate(report);
    expect(() => parse(report)).toThrow('COMPARISON_RESPONSE_INVALID');
  });
  it.each([
    'NaN',
    'Infinity',
    '1e2',
    '01',
    '+1',
    ' 1',
    '1.',
    '-1',
    '9'.repeat(400),
    1,
    true,
    undefined,
  ])('rejects nonfinite or coerced NAV %s', (value) => {
    const report = comparisonReport();
    (report.points[1].strategy as unknown as Record<string, unknown>).nav = value;
    expect(() => parse(report)).toThrow();
  });
  it('accepts negative returns and precise decimal endpoint equality without float rounding', () => {
    const report = comparisonReport();
    report.points[3].strategy.nav = '0.96';
    report.points[3].strategy.equity = '96000';
    report.points[3].strategy.cumulative_return = '-0.04';
    updateSummary(report);
    report.summary.strategy.end_equity = '96000.00000000000000000000000000000000000000';
    expect(parse(report)).toBe(report);
  });
  it('rejects an unknown amount disguised as zero on a missing side', () => {
    const report = comparisonReport(account, { kind: 'middle_gap' });
    report.points[2].benchmark.equity = '0';
    expect(() => parse(report)).toThrow();
  });
  it('accepts a complete side with NAV hidden because its counterpart is unavailable', () => {
    const report = comparisonReport(account, { kind: 'end_gap' });
    expect(report.points[3].strategy.status).toBe('complete');
    expect(parse(report).points[3].strategy.nav).toBeNull();
  });
  it('accepts invalid known equity but never grants it a comparable NAV', () => {
    const report = comparisonReport();
    const point = report.points[2];
    point.strategy.status = 'invalid';
    point.strategy.reasons = ['COMPARISON_HISTORICAL_FACTS_CHANGED'];
    point.strategy.nav = point.strategy.cumulative_return = null;
    point.benchmark.nav = point.benchmark.cumulative_return = null;
    point.comparable = false;
    point.reasons = ['COMPARISON_STRATEGY_INVALID', ...point.strategy.reasons];
    expect(parse(updateSummary(report)).points[2].strategy.equity).toBe('104000');
  });
});

describe('exact ranges', () => {
  it('binds a cropped point set to original report/time and does not rebase NAV', () => {
    const full = comparisonReport(),
      range = { start_at: full.points[1].as_of, end_at: full.end_at };
    const view = comparisonRangeReport(full, range);
    expect(
      parseComparisonReport(view, account, 'fixture', pairId, full.report_id, range, full),
    ).toBe(view);
    expect(view.points[0].strategy.nav).toBe('1.02');
    expect(view.summary.strategy.cumulative_return).toBe('0.06');
    expect(view.summary.strategy.period_return).not.toBe('0.06');
  });
  it('rejects rebased or omitted interior points even when endpoints and summary look valid', () => {
    const full = comparisonReport(),
      range = { start_at: full.start_at, end_at: full.end_at };
    const view = comparisonRangeReport(full, range);
    view.points.splice(2, 1);
    updateSummary(view);
    expect(() =>
      parseComparisonReport(view, account, 'fixture', pairId, full.report_id, range, full),
    ).toThrow('COMPARISON_RANGE_INVALID');
  });
  it('requires the complete source report for a range response', () => {
    const full = comparisonReport(),
      range = { start_at: full.start_at, end_at: full.end_at };
    expect(() =>
      parseComparisonReport(full, account, 'fixture', pairId, full.report_id, range),
    ).toThrow('COMPARISON_RANGE_INVALID');
  });
  it.each(['report_id', 'known_at', 'published_at'] as const)(
    'rejects range response from another frozen %s',
    (field) => {
      const full = comparisonReport(),
        range = { start_at: full.points[1].as_of, end_at: full.end_at };
      const view = comparisonRangeReport(full, range);
      view[field] = field === 'report_id' ? 'f'.repeat(64) : '2026-09-23T08:00:01.000002Z';
      expect(() =>
        parseComparisonReport(view, account, 'fixture', pairId, full.report_id, range, full),
      ).toThrow();
    },
  );
  it('supports a single existing point and zero start NAV without inventing a period return', () => {
    const full = comparisonReport();
    full.points[1].strategy.nav = '0';
    full.points[1].strategy.equity = '0';
    full.points[1].strategy.cumulative_return = '-1';
    const range = { start_at: full.points[1].as_of, end_at: full.points[1].as_of };
    const view = comparisonRangeReport(full, range);
    expect(
      parseComparisonReport(view, account, 'fixture', pairId, full.report_id, range, full).summary
        .strategy.period_return,
    ).toBeNull();
    expect(view.summary.reasons).toContain('RANGE_START_NAV_ZERO');
  });
});

describe('history and live selection are distinct', () => {
  it.each(['waiting', 'blocked', 'pending'] as const)(
    'accepts %s without current report or synthetic amounts',
    (status) => {
      const value = comparisonHistory(account, status === 'waiting' ? [] : [comparisonReport()], {
        status,
      });
      expect(history(value).current_report_id).toBeNull();
    },
  );
  it('accepts an explicitly reused complete report older than latest incomplete publication', () => {
    const old = comparisonReport(),
      latest = comparisonReport(account, { kind: 'end_gap', reportId: 'b'.repeat(64) });
    const value = comparisonHistory(account, [latest, old], {
      status: 'ready',
      currentReportId: old.report_id,
    });
    expect(history(value).current_report_id).toBe(old.report_id);
    expect(value.latest_report_id).toBe(latest.report_id);
  });
  it('accepts current report outside current history page', () => {
    const value = comparisonHistory(account, [comparisonReport()], {
      currentReportId: 'b'.repeat(64),
    });
    expect(history(value).current_report_id).toBe('b'.repeat(64));
  });
  it.each([
    (v: ComparisonReports) => {
      v.account_id = 'other';
    },
    (v: ComparisonReports) => {
      v.pair_id = 'f'.repeat(64);
    },
    (v: ComparisonReports) => {
      v.currency = 'USD';
    },
    (v: ComparisonReports) => {
      v.current_report_id = null;
    },
    (v: ComparisonReports) => {
      v.current_status = 'blocked';
    },
    (v: ComparisonReports) => {
      v.items.push(v.items[0]);
    },
    (v: ComparisonReports) => {
      v.latest_report_id = 'f'.repeat(64);
    },
    (v: ComparisonReports) => {
      v.has_more = true;
    },
    (v: ComparisonReports) => {
      v.next_cursor = 'not valid!';
    },
    (v: ComparisonReports) => {
      v.items = [];
      v.has_more = true;
      v.next_cursor = 'page2';
    },
    (v: ComparisonReports) => {
      v.job = null;
    },
    (v: ComparisonReports) => {
      v.job!.last_checked_at = null;
    },
    (v: ComparisonReports) => {
      v.job!.next_check_at = '2026-09-20T00:00:00Z';
    },
  ])('rejects inconsistent history/selection boundary %#', (mutate) => {
    const value = comparisonHistory();
    mutate(value);
    expect(() => history(value)).toThrow();
  });
  it('rejects current report when the entire history is empty', () => {
    expect(() =>
      history(comparisonHistory(account, [], { status: 'ready', currentReportId: 'a'.repeat(64) })),
    ).toThrow();
  });
  it('keeps watermark fixed while allowing later pages to report a different live selection', () => {
    const full = comparisonReport(),
      old = comparisonReport(account, { reportId: 'b'.repeat(64) });
    const page = {
      cursor: 'page2',
      latest: full.report_id,
      reports: [full.report_id],
      cursors: ['page1'],
    };
    const value = comparisonHistory(account, [old], {
      latestReportId: full.report_id,
      status: 'pending',
    });
    expect(parseComparisonReports(value, account, 'fixture', pairId, page).current_status).toBe(
      'pending',
    );
    const duplicate = { ...value, items: [full] };
    expect(() => parseComparisonReports(duplicate, account, 'fixture', pairId, page)).toThrow();
    for (const next_cursor of ['page1', 'page2'])
      expect(() =>
        parseComparisonReports(
          { ...value, has_more: true, next_cursor },
          account,
          'fixture',
          pairId,
          page,
        ),
      ).toThrow();
    expect(() =>
      parseComparisonReports(
        { ...value, latest_report_id: old.report_id },
        account,
        'fixture',
        pairId,
        page,
      ),
    ).toThrow();
  });
});

describe('GET requests and fixed exports', () => {
  it('passes account/scope/pagination/signal without writes or caching', async () => {
    const value = comparisonHistory(),
      fetch = respond(value),
      abort = new AbortController();
    expect(
      await getComparisonReports(account, 'fixture', pairId, initialComparisonPage, abort.signal),
    ).toEqual(value);
    expect(fetch.mock.calls[0]).toEqual(
      expect.arrayContaining([
        expect.stringContaining('/comparison-reports?scope=fixture&limit=20'),
      ]),
    );
    expect(fetch.mock.calls[0][1]).toEqual({ cache: 'no-store', signal: abort.signal });
  });
  it('requests exact range and rejects arbitrary date before making a request', async () => {
    const full = comparisonReport(),
      range = { start_at: full.points[1].as_of, end_at: full.end_at };
    const fetch = respond(comparisonRangeReport(full, range));
    expect(
      (
        await getComparisonReport(
          account,
          'fixture',
          pairId,
          full.report_id,
          range,
          undefined,
          full,
        )
      ).start_at,
    ).toBe(range.start_at);
    const url = new URL(String(fetch.mock.calls[0][0]), 'http://localhost');
    expect(url.searchParams.get('start_at')).toBe(range.start_at);
    await expect(
      getComparisonReport(
        account,
        'fixture',
        pairId,
        full.report_id,
        { ...range, start_at: '2026-09-22T06:00:00Z' },
        undefined,
        full,
      ),
    ).rejects.toThrow('COMPARISON_RANGE_INVALID');
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it('does not retain successful data after a failed refresh', async () => {
    const fetch = respond(comparisonHistory());
    await getComparisonReports(account, 'fixture', pairId);
    fetch.mockImplementationOnce(async () => new Response('{}', { status: 503 }));
    await expect(getComparisonReports(account, 'fixture', pairId)).rejects.toThrow(
      'COMPARISON_REQUEST_FAILED',
    );
  });
  it.each(['csv', 'json'] as const)('downloads only a bound %s derivative', async (format) => {
    const service = comparisonService();
    vi.stubGlobal('fetch', service.fetch);
    const full = comparisonReport(),
      range = { start_at: full.points[1].as_of, end_at: full.end_at };
    const report = comparisonRangeReport(full, range);
    const blob = await getComparisonExport(account, 'fixture', pairId, report, format, range);
    expect(blob.type).toBe(format === 'csv' ? 'text/csv' : 'application/json');
    expect(blob.size).toBeGreaterThan(3);
    expect(service.calls.at(-1)!.url).toContain(`/comparison-reports/${full.report_id}/export?`);
  });
  it.each([
    'X-Laicai-Report-Id',
    'X-Laicai-Pair-Id',
    'X-Laicai-Range-Start',
    'X-Laicai-Range-End',
    'X-Laicai-Known-At',
    'X-Laicai-Published-At',
  ])('rejects wrong export receipt %s', async (header) => {
    const report = comparisonReport(),
      headers: Record<string, string> = comparisonExportHeaders(report, 'csv');
    headers[header] = header.includes('-Id') ? 'f'.repeat(64) : '2026-09-23T08:00:01.000002Z';
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('\ufeffa,b\r\n', { headers })),
    );
    await expect(getComparisonExport(account, 'fixture', pairId, report, 'csv')).rejects.toThrow(
      'COMPARISON_EXPORT_INVALID',
    );
  });
  it.each(['bom', 'content-type', 'http'])('rejects malformed CSV %s', async (kind) => {
    const report = comparisonReport(),
      headers = comparisonExportHeaders(report, 'csv');
    if (kind === 'content-type') headers['Content-Type'] = 'text/html';
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(kind === 'bom' ? 'a,b\r\n' : '\ufeffa,b\r\n', {
            headers,
            status: kind === 'http' ? 403 : 200,
          }),
      ),
    );
    await expect(
      getComparisonExport(account, 'fixture', pairId, report, 'csv'),
    ).rejects.toBeInstanceOf(ComparisonApiError);
  });
  it('rejects JSON export with changed point or summary despite correct receipt headers', async () => {
    const report = comparisonReport(),
      document = comparisonExportDocument(report);
    document.summary.strategy.period_return = '0.99';
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(JSON.stringify(document), {
            headers: comparisonExportHeaders(report, 'json'),
          }),
      ),
    );
    await expect(getComparisonExport(account, 'fixture', pairId, report, 'json')).rejects.toThrow(
      'COMPARISON_EXPORT_INVALID',
    );
  });
  it('does not make unknown endpoints or another account pair succeed in the mock service', async () => {
    const other = accountFixture('fixture-account-2'),
      service = comparisonService([account, other]);
    const first = service.comparison.histories.get(account.id)!,
      second = service.comparison.histories.get(other.id)!;
    expect(first.pair_id).not.toBe(second.pair_id);
    expect(
      (
        await service.fetch(
          `/api/v1/simulations/accounts/${other.id}/comparison-reports/${first.current_report_id}?scope=fixture`,
        )
      ).status,
    ).toBe(404);
    expect((await service.fetch('/api/v1/unknown')).ok).toBe(false);
  });
  it('provides honest errors without exposing server exception text', () => {
    expect(comparisonError(new ComparisonApiError('COMPARISON_RESPONSE_INVALID'))).toContain(
      '未显示',
    );
    expect(comparisonError(new ComparisonApiError('COMPARISON_RANGE_INVALID'))).toContain('端点');
    expect(comparisonError(new ComparisonApiError('DENIED', 403))).toContain('尚未开放');
    expect(comparisonError(new Error('postgresql://secret'))).not.toContain('secret');
  });
});
