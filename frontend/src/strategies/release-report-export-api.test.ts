import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { configureApiAccess } from '../platform/api-fetch';
import { getHostJournalRegistration } from '../platform/host-journal-export-registration';
import {
  exportReleaseReport,
  releaseReportExportError,
  validateReleaseReportExport,
  ReleaseReportExportApiError,
  type ReleaseReportExportFormat,
} from './release-report-export-api';
import {
  EXPORT_CSV_HEADER,
  releaseReportExportBytes,
  releaseReportExportFixture,
  releaseReportExportResponse,
} from './release-report-export.test-support';

beforeEach(() => configureApiAccess(false));
afterEach(() => {
  configureApiAccess(false);
  vi.unstubAllGlobals();
});
type Fixture = ReturnType<typeof releaseReportExportFixture>;
const invalid = { code: 'INVALID_RESPONSE', status: 502 };
const badOptions = { code: 'INVALID_OPTIONS', status: 422 };
function download(value: Fixture, format: ReleaseReportExportFormat, signal?: AbortSignal) {
  return exportReleaseReport(value.release, value.reference, value.report, format, signal);
}
function check(bytes: Uint8Array, value: Fixture, format: ReleaseReportExportFormat) {
  return validateReleaseReportExport(bytes, value.release, value.reference, value.report, format);
}
function replace(value: unknown, path: string, replacement: unknown) {
  const keys = path.split('.');
  let current = value as Record<string, unknown>;
  for (const key of keys.slice(0, -1)) current = current[key] as Record<string, unknown>;
  current[keys.at(-1)!] = replacement;
}
function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
function reversed(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(reversed);
  if (value && typeof value === 'object')
    return Object.fromEntries(
      Object.entries(value)
        .reverse()
        .map(([key, child]) => [key, reversed(child)]),
    );
  return value;
}

describe('explicit exact-report export request and original byte identity', () => {
  it.each(['json', 'csv'] as const)(
    'binds recorded registration to the fully verified %s Blob without changing any bytes',
    async (format) => {
      const value = releaseReportExportFixture(),
        bytes = releaseReportExportBytes(format, value.report);
      const response = releaseReportExportResponse(format, value.report, bytes);
      response.headers.set('X-Laicai-Host-Journal-ID', 'a'.repeat(32));
      response.headers.set('X-Laicai-Host-Journal-Status', 'recorded');
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      const blob = await download(value, format);
      expect(getHostJournalRegistration(blob)).toEqual({
        status: 'recorded',
        occurrence_id: 'a'.repeat(32),
      });
      expect([...new Uint8Array(await blob.arrayBuffer())]).toEqual([...bytes]);
    },
  );
  it.each(['missing', 'bad', 'disabled', 'unconfirmed'] as const)(
    'keeps a valid original body downloadable when registration is %s',
    async (kind) => {
      const value = releaseReportExportFixture(),
        response = releaseReportExportResponse('json', value.report);
      if (kind !== 'missing')
        response.headers.set('X-Laicai-Host-Journal-Status', kind === 'bad' ? 'recorded' : kind);
      if (kind === 'bad')
        response.headers.set('X-Laicai-Host-Journal-ID', 'private-invalid-header');
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      const blob = await download(value, 'json');
      expect(getHostJournalRegistration(blob)).toEqual({
        status: kind === 'disabled' ? 'disabled' : 'unconfirmed',
        occurrence_id: null,
      });
      expect([...new Uint8Array(await blob.arrayBuffer())]).toEqual([
        ...releaseReportExportBytes('json', value.report),
      ]);
    },
  );
  it('cannot turn a valid recorded header into permission to accept a corrupt body', async () => {
    const value = releaseReportExportFixture(),
      response = releaseReportExportResponse('json', value.report, new TextEncoder().encode('{}'));
    response.headers.set('X-Laicai-Host-Journal-ID', 'a'.repeat(32));
    response.headers.set('X-Laicai-Host-Journal-Status', 'recorded');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    await expect(download(value, 'json')).rejects.toMatchObject(invalid);
  });
  it.each(['json', 'csv'] as const)(
    'performs one %s GET and returns the original verified bytes',
    async (format) => {
      const value = releaseReportExportFixture(),
        bytes = releaseReportExportBytes(format, value.report);
      const fetch = vi
        .fn()
        .mockResolvedValue(releaseReportExportResponse(format, value.report, bytes));
      vi.stubGlobal('fetch', fetch);
      const controller = new AbortController();
      const blob = await download(value, format, controller.signal);
      expect([...new Uint8Array(await blob.arrayBuffer())]).toEqual([...bytes]);
      expect(blob.type).toBe(format === 'json' ? 'application/json' : 'text/csv');
      expect(fetch).toHaveBeenCalledExactlyOnceWith(
        `/api/v1/backtests/reports/${value.report.id}/export?format=${format}`,
        {
          method: 'GET',
          cache: 'no-store',
          redirect: 'error',
          headers: { Accept: format === 'json' ? 'application/json' : 'text/csv' },
          signal: controller.signal,
        },
      );
      expect(
        fetch.mock.calls.some(([url]) => /datasets|\/runs|strategies|capabilit/.test(String(url))),
      ).toBe(false);
    },
  );

  it('accepts JSON key reordering and whitespace without replacing any actual received bytes', async () => {
    const value = releaseReportExportFixture();
    const bytes = new TextEncoder().encode(JSON.stringify(reversed(value.report), null, 2));
    expect(() => check(bytes, value, 'json')).not.toThrow();
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(releaseReportExportResponse('json', value.report, bytes)),
    );
    expect([...new Uint8Array(await (await download(value, 'json')).arrayBuffer())]).toEqual([
      ...bytes,
    ]);
  });

  it('keeps CSV BOM, sixteen columns, CRLF, exact high precision and nulls instead of zero', () => {
    const value = releaseReportExportFixture();
    value.report.result.series[0].strategy.complete = false;
    value.report.result.series[0].strategy.nav = null;
    value.report.result.series[0].strategy.equity = null;
    value.report.result.series[1].strategy.equity = '999999999999.990000000000000001';
    const bytes = releaseReportExportBytes('csv', value.report);
    expect([...bytes.slice(0, 3)]).toEqual([239, 187, 191]);
    const text = new TextDecoder('utf-8', { ignoreBOM: true }).decode(bytes);
    expect(text.startsWith('\uFEFF' + EXPORT_CSV_HEADER + '\r\n')).toBe(true);
    expect(EXPORT_CSV_HEADER.split(',')).toHaveLength(16);
    const first = text.split('\r\n')[1].split(',');
    expect(first).toHaveLength(16);
    expect(first[10]).toBe('');
    expect(first[12]).toBe('');
    expect(first.slice(14)).toEqual(['', '']);
    expect(text).toContain('999999999999.990000000000000001');
    expect(text).toContain('0.000000000000000123,-0.000000000000000001\r\n');
    expect(text.endsWith('\r\n')).toBe(true);
    expect(() => check(bytes, value, 'csv')).not.toThrow();
  });

  it('binds the original clicked snapshot even if caller objects change while HTTP is pending', async () => {
    const value = releaseReportExportFixture(),
      original = releaseReportExportBytes('json', value.report),
      response = deferred<Response>();
    const fetch = vi.fn((input: RequestInfo | URL) => {
      expect(String(input)).toContain(value.target.reportId);
      return response.promise;
    });
    vi.stubGlobal('fetch', fetch);
    const pending = download(value, 'json');
    value.report.id = 'a'.repeat(64);
    value.report.environment.export_note = 'changed after click';
    response.resolve(
      releaseReportExportResponse('json', { ...value.report, id: value.target.reportId }, original),
    );
    expect([...new Uint8Array(await (await pending).arrayBuffer())]).toEqual([...original]);
    expect(String(fetch.mock.calls[0][0])).toContain(value.target.reportId);
  });
});

describe('complete JSON content admission', () => {
  it.each([
    ['id', 'a'.repeat(64)],
    ['run_id', '20000000-0000-4000-8000-000000000002'],
    ['release_id', '20000000-0000-4000-8000-000000000002'],
    ['data_mode', 'real'],
    ['result.manifest.input.initial_cash', '100000'],
    ['result.strategy_metrics.fees', '25.0'],
    ['result.series.0.strategy.equity', 100000],
    ['result.series.0.strategy.nav', null],
    ['result.series.0.strategy_daily_return', '0'],
    ['result.manifest.input.rules.minimum_fee', 0],
    ['environment.extra', 'not in the original public report'],
    ['derived_export_allowed', true],
    ['result.manifest.input.bars', []],
    ['result.manifest.input.dividends', []],
    ['result.manifest.input.splits', []],
  ])(
    'rejects additional or changed JSON field %s without normalizing strings or types',
    (path, replacement) => {
      const value = releaseReportExportFixture(),
        body = structuredClone(value.report);
      replace(body, path, replacement);
      expect(() => check(new TextEncoder().encode(JSON.stringify(body)), value, 'json')).toThrow(
        'INVALID_RESPONSE',
      );
    },
  );

  it.each(['environment', 'result', 'id'])(
    'rejects repeated JSON %s even if the final value equals the original',
    (key) => {
      const value = releaseReportExportFixture(),
        text = JSON.stringify(value.report);
      const body =
        '{' + JSON.stringify(key) + ':{"PRIVATE_RAW":"hidden overwritten data"},' + text.slice(1);
      expect(() => check(new TextEncoder().encode(body), value, 'json')).toThrow(
        'INVALID_RESPONSE',
      );
    },
  );

  it('rejects escaped duplicate keys and nested duplicates', () => {
    const value = releaseReportExportFixture(),
      text = JSON.stringify(value.report);
    const escaped = '{"\\u0069d":"overwritten",' + text.slice(1);
    const nested = text.replace('"environment":{', '"environment":{"export_note":"hidden",');
    for (const body of [escaped, nested])
      expect(() => check(new TextEncoder().encode(body), value, 'json')).toThrow(
        'INVALID_RESPONSE',
      );
  });

  it('rejects reordered arrays and missing fields', () => {
    const value = releaseReportExportFixture(),
      body = structuredClone(value.report);
    body.result.series.reverse();
    expect(() => check(new TextEncoder().encode(JSON.stringify(body)), value, 'json')).toThrow(
      'INVALID_RESPONSE',
    );
    delete (body.environment as Record<string, unknown>).export_note;
    body.result.series.reverse();
    expect(() => check(new TextEncoder().encode(JSON.stringify(body)), value, 'json')).toThrow(
      'INVALID_RESPONSE',
    );
  });

  it.each(['', 'not-json', '<html>PRIVATE_TRACE</html>', '\uFEFF'])(
    'rejects invalid JSON bytes %j',
    (body) => {
      const value = releaseReportExportFixture();
      expect(() => check(new TextEncoder().encode(body), value, 'json')).toThrow(
        'INVALID_RESPONSE',
      );
    },
  );

  it('rejects invalid UTF8 rather than replacing bytes inside an otherwise matching string', () => {
    const value = releaseReportExportFixture();
    value.report.environment.export_note = '\uFFFD';
    const text = JSON.stringify(value.report),
      before = text.split('�')[0],
      after = text.split('�')[1];
    const a = new TextEncoder().encode(before),
      b = new TextEncoder().encode(after),
      bytes = new Uint8Array(a.length + 1 + b.length);
    bytes.set(a);
    bytes[a.length] = 255;
    bytes.set(b, a.length + 1);
    expect(() => check(bytes, value, 'json')).toThrow('INVALID_RESPONSE');
  });
});

describe('canonical Python csv.writer public-series contract', () => {
  it.each([
    ['missing BOM', (text: string) => text.slice(1)],
    ['LF instead of CRLF', (text: string) => text.replaceAll('\r\n', '\n')],
    ['missing final CRLF', (text: string) => text.slice(0, -2)],
    ['reordered columns', (text: string) => text.replace('report_id,kind,', 'kind,report_id,')],
    [
      'extra raw column',
      (text: string) =>
        text.replace(
          'strategy_return,benchmark_return',
          'strategy_return,benchmark_return,historical_volume',
        ),
    ],
    [
      'lost precision',
      (text: string) => text.replaceAll('0.000000000000000123', '0.0000000000000001'),
    ],
    ['null to zero', (text: string) => text.replace(',,\r\n', ',0,0\r\n')],
    [
      'unnecessary quotes',
      (text: string) => text.replace('historical_backtest', '"historical_backtest"'),
    ],
    [
      'quote escaping',
      (text: string) => text.replace('historical_backtest', '"historical_""backtest"'),
    ],
    ['different scope', (text: string) => text.replaceAll(',fixture,', ',real,')],
    ['Unicode alteration', (text: string) => text.replace(',CNY,', ',人民币,')],
  ])('rejects CSV %s', (_name, change) => {
    const value = releaseReportExportFixture(),
      text = new TextDecoder('utf-8', { ignoreBOM: true }).decode(
        releaseReportExportBytes('csv', value.report),
      );
    expect(() => check(new TextEncoder().encode(change(text)), value, 'csv')).toThrow(
      'INVALID_RESPONSE',
    );
  });

  it('rejects missing, duplicate, reordered or additional series rows', () => {
    const value = releaseReportExportFixture(),
      lines = new TextDecoder('utf-8', { ignoreBOM: true })
        .decode(releaseReportExportBytes('csv', value.report))
        .split('\r\n');
    for (const changed of [
      lines.filter((_, i) => i !== 1),
      [...lines.slice(0, 2), lines[1], ...lines.slice(2)],
      [lines[0], lines[2], lines[1], ...lines.slice(3)],
    ])
      expect(() => check(new TextEncoder().encode(changed.join('\r\n')), value, 'csv')).toThrow(
        'INVALID_RESPONSE',
      );
  });
});

describe('bad admitted inputs cannot cause an export request', () => {
  it.each([
    ['release.config_hash', 'bad'],
    ['reference.scope', 'real'],
    ['reference.extra', true],
    ['reference.item.status', 'queued'],
    ['reference.item.report_id', 'a'.repeat(64)],
    ['report.result.manifest.input.strategy.code_hash', 'c'.repeat(64)],
    ['report.created_at', '2026-10-24T04:00:00.000002Z'],
    ['report.result.manifest.input.bars', []],
    ['report.result.manifest.input.dividends', []],
    ['report.result.manifest.input.splits', []],
    ['report.result.manifest.input.calendar', { sessions: [] }],
    ['report.result.strategy_account.entitlements', []],
    ['report.result.benchmark_account.entitlements', []],
    ['report.result.strategy_account.orders', [{ evidence: null }]],
    ['report.result.benchmark_account.orders', [{ request: { historical_volume: '5000' } }]],
    [
      'report.result.strategy_account.orders',
      [{ request: { historical_volume_at: '2026-01-01T00:00:00Z' } }],
    ],
    [
      'report.result.strategy_account.orders',
      [{ request: { historical_volume_available_at: '2026-01-01T00:00:00Z' } }],
    ],
    ['report.environment.extra', undefined],
    ['report.environment.extra', NaN],
    ['report.environment.extra', -0],
    ['report.environment.extra', 9007199254740992],
  ])(
    'rejects %s before any HTTP, including private fields present in the original object',
    async (path, replacement) => {
      const value = releaseReportExportFixture();
      replace(value, path, replacement);
      const fetch = vi.fn();
      vi.stubGlobal('fetch', fetch);
      await expect(download(value, 'json')).rejects.toMatchObject(badOptions);
      expect(fetch).not.toHaveBeenCalled();
    },
  );

  it.each(['xml', '', undefined, null])(
    'rejects unsupported format %j before IO',
    async (format) => {
      const fetch = vi.fn();
      vi.stubGlobal('fetch', fetch);
      await expect(
        download(releaseReportExportFixture(), format as ReleaseReportExportFormat),
      ).rejects.toMatchObject(badOptions);
      expect(fetch).not.toHaveBeenCalled();
    },
  );

  it('does not derive absent CSV daily returns or replace them with zero', async () => {
    const value = releaseReportExportFixture();
    delete (value.report.result.series[0] as unknown as Record<string, unknown>)
      .strategy_daily_return;
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(download(value, 'csv')).rejects.toMatchObject(badOptions);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('rejects cycles, sparse arrays and getters without evaluating the getter', async () => {
    for (const kind of ['cycle', 'sparse', 'getter']) {
      const value = releaseReportExportFixture(),
        getter = vi.fn(() => 'private');
      if (kind === 'cycle') value.report.environment.cycle = value.report;
      if (kind === 'sparse') value.report.environment.array = new Array(1);
      if (kind === 'getter')
        Object.defineProperty(value.report.environment, 'private', {
          enumerable: true,
          get: getter,
        });
      const fetch = vi.fn();
      vi.stubGlobal('fetch', fetch);
      await expect(download(value, 'json')).rejects.toMatchObject(badOptions);
      expect(fetch).not.toHaveBeenCalled();
      expect(getter).not.toHaveBeenCalled();
    }
  });
});

describe('strict transport and static permission failures', () => {
  it.each([400, 401, 403, 404, 409, 422, 500, 503, 206])(
    'does not consume private failure HTTP %s or retry a different report',
    async (status) => {
      // Explicit unit response; this does not claim a real source-permission rejection.
      const response = new Response('<html>PRIVATE_PASSWORD_AND_TOKEN</html>', { status });
      const bytes = vi.spyOn(response, 'arrayBuffer'),
        text = vi.spyOn(response, 'text'),
        json = vi.spyOn(response, 'json');
      const fetch = vi.fn().mockResolvedValue(response);
      vi.stubGlobal('fetch', fetch);
      const error = await download(releaseReportExportFixture(), 'json').catch(
        (caught: unknown) => caught,
      );
      expect(error).toBeInstanceOf(ReleaseReportExportApiError);
      expect(error).toMatchObject({ status });
      expect(String(error)).not.toContain('PRIVATE');
      expect(releaseReportExportError(error)).not.toContain('PRIVATE');
      if (status === 403) expect(releaseReportExportError(error)).toContain('服务端未允许');
      expect(bytes).not.toHaveBeenCalled();
      expect(text).not.toHaveBeenCalled();
      expect(json).not.toHaveBeenCalled();
      expect(fetch).toHaveBeenCalledOnce();
    },
  );

  for (const format of ['json', 'csv'] as const) {
    it.each([
      ['Content-Type', null],
      ['Content-Type', 'text/html'],
      ['Content-Type', 'application/json-extra'],
      ['Content-Type', 'text/csv; charset=gbk'],
      ['Cache-Control', null],
      ['Cache-Control', 'private, max-age=60'],
      ['X-Content-Type-Options', null],
      ['X-Content-Type-Options', 'sniff'],
      ['Content-Disposition', null],
      ['Content-Disposition', 'inline'],
      ['Content-Disposition', 'attachment; filename="../../private.json"'],
      ['Content-Disposition', 'attachment; filename="backtest-bad.json"'],
      ['Content-Disposition', "attachment; filename*=UTF-8''report.json"],
    ])(
      `${format} refuses invalid download header %s=%j before body delivery`,
      async (header, value) => {
        const fixture = releaseReportExportFixture(),
          response = releaseReportExportResponse(format, fixture.report);
        if (value === null) response.headers.delete(header);
        else response.headers.set(header, value);
        const body = vi.spyOn(response, 'arrayBuffer');
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
        await expect(download(fixture, format)).rejects.toMatchObject(invalid);
        expect(body).not.toHaveBeenCalled();
      },
    );

    it(`${format} rejects redirected success and mismatching filename extension`, async () => {
      const value = releaseReportExportFixture(),
        redirect = releaseReportExportResponse(format, value.report);
      Object.defineProperty(redirect, 'redirected', { value: true });
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(redirect));
      await expect(download(value, format)).rejects.toMatchObject(invalid);
      const extension = releaseReportExportResponse(format, value.report);
      extension.headers.set(
        'Content-Disposition',
        `attachment; filename="backtest-${value.report.id}.${format === 'json' ? 'csv' : 'json'}"`,
      );
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(extension));
      await expect(download(value, format)).rejects.toMatchObject(invalid);
    });
  }

  it('bounds actual UTF8 bytes at exactly 8MiB, not JavaScript character count', async () => {
    const value = releaseReportExportFixture(),
      original = JSON.stringify(value.report),
      encoded = new TextEncoder().encode(original).length;
    expect(encoded).toBeGreaterThan(original.length);
    for (const size of [8 * 1024 * 1024, 8 * 1024 * 1024 + 1]) {
      const bytes = new TextEncoder().encode(original + ' '.repeat(size - encoded));
      expect(bytes.length).toBe(size);
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(releaseReportExportResponse('json', value.report, bytes)),
      );
      if (size === 8 * 1024 * 1024) expect((await download(value, 'json')).size).toBe(size);
      else await expect(download(value, 'json')).rejects.toMatchObject(invalid);
    }
  });

  it('rejects an oversized CSV instead of truncating or admitting a prefix', async () => {
    const value = releaseReportExportFixture(),
      bytes = new Uint8Array(8 * 1024 * 1024 + 1);
    bytes.set(releaseReportExportBytes('csv', value.report));
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(releaseReportExportResponse('csv', value.report, bytes)),
    );
    await expect(download(value, 'csv')).rejects.toMatchObject(invalid);
  });

  it('never renders arbitrary network or unknown exception messages', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('PRIVATE_DRIVER_PASSWORD')));
    const error = await download(releaseReportExportFixture(), 'json').catch(
      (caught: unknown) => caught,
    );
    expect(error).toMatchObject({ code: 'UNAVAILABLE' });
    expect(String(error)).not.toContain('PRIVATE');
    expect(releaseReportExportError(new Error('PRIVATE_HTML'))).not.toContain('PRIVATE');
  });
});

describe('abort ownership and late binary bodies', () => {
  it('performs no request when already aborted', async () => {
    const controller = new AbortController();
    controller.abort();
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(
      download(releaseReportExportFixture(), 'json', controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(fetch).not.toHaveBeenCalled();
  });
  it('rejects a late successful fetch that ignored cancellation', async () => {
    const value = releaseReportExportFixture(),
      late = deferred<Response>(),
      controller = new AbortController();
    const fetch = vi.fn(() => late.promise);
    vi.stubGlobal('fetch', fetch);
    const pending = download(value, 'json', controller.signal),
      rejected = expect(pending).rejects.toMatchObject({ name: 'AbortError' });
    controller.abort();
    late.resolve(releaseReportExportResponse('json', value.report));
    await rejected;
    expect(fetch).toHaveBeenCalledOnce();
  });
  it.each(['resolve', 'reject'] as const)(
    'preserves AbortError when a cancelled body later %s',
    async (settlement) => {
      const value = releaseReportExportFixture(),
        response = releaseReportExportResponse('csv', value.report),
        late = deferred<ArrayBuffer>(),
        controller = new AbortController();
      const read = vi.fn(() => late.promise);
      Object.defineProperty(response, 'arrayBuffer', { value: read });
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      const pending = download(value, 'csv', controller.signal),
        rejected = expect(pending).rejects.toMatchObject({ name: 'AbortError' });
      await vi.waitFor(() => expect(read).toHaveBeenCalledOnce());
      controller.abort();
      if (settlement === 'resolve')
        late.resolve(releaseReportExportBytes('csv', value.report).slice().buffer);
      else late.reject(new Error('PRIVATE_BODY_CANCELLED'));
      await rejected;
    },
  );
  it('preserves cancellation during fetch rejection and does not convert it into permission refusal', async () => {
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        throw new Error('PRIVATE_FETCH_CANCELLED');
      }),
    );
    await expect(
      download(releaseReportExportFixture(), 'json', controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
  });
});
