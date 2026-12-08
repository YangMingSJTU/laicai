import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { configureApiAccess } from '../platform/api-fetch';
import { directoryRelease, directoryResponse } from './release-directory.test-support';
import {
  getReleaseBacktestReference,
  getTargetedReleaseReport,
  parseReleaseBacktestReference,
  releaseReportTargetError,
  validReleaseReportTarget,
} from './release-report-target-api';
import { releaseReportTargetFixture } from './release-report-target.test-support';
import type { ReleaseReportTarget } from './strategy-links';

beforeEach(() => configureApiAccess(false));
afterEach(() => {
  configureApiAccess(false);
  vi.unstubAllGlobals();
});

type Fixture = ReturnType<typeof releaseReportTargetFixture>;
function referenceUrl(value: Fixture) {
  return (
    `/api/v1/strategies/releases/${value.release.id}/backtests/${value.target.runId}?` +
    new URLSearchParams({
      scope: value.reference.scope,
      instrument_id: value.reference.instrument_id,
      report_id: value.target.reportId,
    })
  );
}
const reportUrl = (value: Fixture) => `/api/v1/backtests/reports/${value.target.reportId}`;
function exactReads(value: Fixture, second?: Response) {
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(init?.method ?? 'GET').toBe('GET');
    const url = String(input);
    if (url === referenceUrl(value)) return directoryResponse(value.reference);
    if (url === reportUrl(value)) return second ?? directoryResponse(value.report);
    throw new Error('UNEXPECTED_READ_OUTSIDE_EXACT_REPORT');
  });
  vi.stubGlobal('fetch', fetch);
  return fetch;
}
function replace(value: unknown, path: string, replacement: unknown) {
  const keys = path.split('.');
  let current = value as Record<string, unknown>;
  for (const key of keys.slice(0, -1)) current = current[key] as Record<string, unknown>;
  current[keys.at(-1)!] = replacement;
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
const invalid = { code: 'INVALID_RESPONSE' };

describe('exact release report reference and frozen report chain', () => {
  it.each(['TEST:RELEASE_TARGET', 'XSHG:510300'])(
    'reads exactly the scoped reference then its fixed report for %s',
    async (instrument) => {
      const value = releaseReportTargetFixture(directoryRelease(undefined, instrument));
      const fetch = exactReads(value);
      const controller = new AbortController();
      expect(
        await getTargetedReleaseReport(value.release, value.target, controller.signal),
      ).toEqual({
        reference: value.reference,
        report: value.report,
      });
      expect(fetch.mock.calls.map(([url]) => String(url))).toEqual([
        referenceUrl(value),
        reportUrl(value),
      ]);
      expect(fetch).toHaveBeenCalledTimes(2);
      for (const [, init] of fetch.mock.calls as [RequestInfo | URL, RequestInit][]) {
        expect(init.method).toBe('GET');
        expect(init.cache).toBe('no-store');
        expect(init.redirect).toBe('error');
        expect(new Headers(init.headers).get('Accept')).toBe('application/json');
        expect(init.signal).toBe(controller.signal);
        expect(init.body).toBeUndefined();
      }
      const url = new URL(referenceUrl(value), 'http://localhost');
      expect([...url.searchParams]).toEqual([
        ['scope', instrument.startsWith('TEST:') ? 'fixture' : 'real'],
        ['instrument_id', instrument],
        ['report_id', value.target.reportId],
      ]);
      expect(
        fetch.mock.calls.some(([url]) => /\/datasets|\/runs[/?]|\/drafts/.test(String(url))),
      ).toBe(false);
    },
  );

  it('returns the original raw six-digit UTC strings and admits an archived exact release', async () => {
    const value = releaseReportTargetFixture();
    value.release.archived = true;
    value.release.lifecycle.archived = true;
    value.reference.checked_at = value.run.updated_at;
    value.report.created_at = value.run.updated_at;
    expect(parseReleaseBacktestReference(value.reference, value.release, value.target)).toBe(
      value.reference,
    );
    exactReads(value);
    const result = await getTargetedReleaseReport(value.release, value.target);
    expect(result.reference.checked_at).toBe(value.run.updated_at);
    expect(result.report.created_at).toBe(value.run.updated_at);
  });

  it('does not read a report while the exact thin reference body is still unadmitted', async () => {
    const value = releaseReportTargetFixture();
    const body = deferred<string>();
    const response = directoryResponse(value.reference);
    const text = vi.fn(() => body.promise);
    Object.defineProperty(response, 'text', { value: text });
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(response)
      .mockResolvedValueOnce(directoryResponse(value.report));
    vi.stubGlobal('fetch', fetch);
    const pending = getTargetedReleaseReport(value.release, value.target);
    await vi.waitFor(() => expect(text).toHaveBeenCalledOnce());
    expect(fetch).toHaveBeenCalledOnce();
    body.resolve(JSON.stringify(value.reference));
    expect((await pending).report).toEqual(value.report);
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it.each([
    ['contract', 'strategy-release-backtests/v1'],
    ['release_id', '20000000-0000-4000-8000-000000000002'],
    ['instrument_id', 'TEST:OTHER'],
    ['scope', 'real'],
    ['config_hash', 'e'.repeat(64)],
    ['code_hash', 'e'.repeat(64)],
    ['extra', 'unrecognized'],
    ['context', 'not-a-directory'],
    ['checked_at', '2026-02-31T00:00:00Z'],
    ['checked_at', '2026-10-24T04:00:00.0000001Z'],
    ['checked_at', '2026-10-24T12:00:00+08:00'],
    ['checked_at', '2020-01-01T00:00:00Z'],
    ['item.id', '20000000-0000-4000-8000-000000000002'],
    ['item.id', 'invalid'],
    ['item.release_id', '20000000-0000-4000-8000-000000000002'],
    ['item.report_id', 'f'.repeat(64)],
    ['item.report_id', null],
    ['item.report_id', 'A'.repeat(64)],
    ['item.kind', 'forward_simulation'],
    ['item.status', 'queued'],
    ['item.status', 'failed'],
    ['item.data_mode', 'real'],
    ['item.instrument_id', 'TEST:OTHER'],
    ['item.dataset_id', ''],
    ['item.currency', 'CNY '],
    ['item.attempt', -1],
    ['item.reason_code', 'private lowercase reason'],
    ['item.created_at', '2020-01-01T00:00:00Z'],
    ['item.updated_at', '2026-10-23T11:59:00Z'],
    ['item.updated_at', '2026-10-24T04:00:00.000002Z'],
    ['item.created_at', '2026-10-23T12:00:00.0000001Z'],
    ['item.start_at', '2026-10-01T08:00:00Z'],
    ['item.initial_cash', '0'],
    ['item.initial_cash', 100000],
    ['item.request', { private: 'must not be accepted' }],
  ])('rejects closed DTO corruption %s before any report read', async (path, replacement) => {
    const value = releaseReportTargetFixture();
    replace(value.reference, path, replacement);
    expect(() =>
      parseReleaseBacktestReference(value.reference, value.release, value.target),
    ).toThrow('INVALID_RESPONSE');
    const fetch = vi.fn().mockResolvedValue(directoryResponse(value.reference));
    vi.stubGlobal('fetch', fetch);
    await expect(getTargetedReleaseReport(value.release, value.target)).rejects.toMatchObject(
      invalid,
    );
    expect(fetch).toHaveBeenCalledOnce();
  });

  it.each([
    'contract',
    'release_id',
    'instrument_id',
    'scope',
    'config_hash',
    'code_hash',
    'checked_at',
    'item',
  ])('rejects a missing top-level %s', (field) => {
    const value = releaseReportTargetFixture();
    const body = { ...value.reference } as Record<string, unknown>;
    delete body[field];
    expect(() => parseReleaseBacktestReference(body, value.release, value.target)).toThrow(
      'INVALID_RESPONSE',
    );
  });

  it.each([null, [], true, 'private text'])('rejects non-object thin body %j', (body) => {
    const value = releaseReportTargetFixture();
    expect(() => parseReleaseBacktestReference(body, value.release, value.target)).toThrow(
      'INVALID_RESPONSE',
    );
  });

  it('does not accept a queued run with a null report pointer', async () => {
    const value = releaseReportTargetFixture();
    value.reference.item.status = 'queued';
    value.reference.item.report_id = null;
    const fetch = vi.fn().mockResolvedValue(directoryResponse(value.reference));
    vi.stubGlobal('fetch', fetch);
    await expect(getTargetedReleaseReport(value.release, value.target)).rejects.toMatchObject(
      invalid,
    );
    expect(fetch).toHaveBeenCalledOnce();
  });

  it.each([
    ['id', 'f'.repeat(64)],
    ['run_id', '20000000-0000-4000-8000-000000000002'],
    ['release_id', '20000000-0000-4000-8000-000000000002'],
    ['dataset_id', 'dataset:foreign'],
    ['data_mode', 'real'],
    ['result.manifest.input.currency', 'USD'],
    ['result.manifest.input.instrument_id', 'TEST:OTHER'],
    ['result.manifest.input.initial_cash', '200000'],
    ['result.manifest.input.decision_delay_minutes', 60],
    ['result.manifest.input.strategy.code_hash', 'c'.repeat(64)],
    [
      'result.manifest.input.strategy.parameters',
      [
        ['fast_period', 8],
        ['slow_period', 21],
      ],
    ],
    ['result.manifest.input.strategy.min_cash_weight', '0.2'],
    ['created_at', '2026-10-24T04:00:00.000002Z'],
    ['created_at', '2026-10-23T12:01:00.0000001Z'],
  ])(
    'rejects a different or late fixed report %s after the two exact GETs',
    async (path, replacement) => {
      const value = releaseReportTargetFixture();
      replace(value.report, path, replacement);
      const fetch = exactReads(value);
      await expect(getTargetedReleaseReport(value.release, value.target)).rejects.toMatchObject(
        invalid,
      );
      expect(fetch.mock.calls.map(([url]) => String(url))).toEqual([
        referenceUrl(value),
        reportUrl(value),
      ]);
    },
  );
});

describe('invalid target options and scope do not initiate IO', () => {
  const valid = releaseReportTargetFixture().target;
  const inherited = Object.assign(Object.create(valid), { unknown_a: 1, unknown_b: 2 });
  it.each([
    null,
    undefined,
    [],
    true,
    'private',
    {},
    { runId: valid.runId },
    { reportId: valid.reportId },
    { ...valid, extra: 'unknown' },
    { ...valid, runId: '' },
    { ...valid, reportId: '' },
    { ...valid, runId: 'AAAAAAAA-0000-4000-8000-000000000001' },
    { ...valid, reportId: 'A'.repeat(64) },
    { ...valid, reportId: 'a'.repeat(63) },
    inherited,
  ])('rejects malformed or inherited target %j with zero HTTP', async (target) => {
    const value = releaseReportTargetFixture();
    expect(validReleaseReportTarget(target)).toBe(false);
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(
      getTargetedReleaseReport(value.release, target as ReleaseReportTarget),
    ).rejects.toMatchObject({ code: 'INVALID_OPTIONS', status: 422 });
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each([
    ['id', 'bad-id'],
    ['config_hash', 'invalid'],
    ['code_hash', 'invalid'],
    ['config.instrument_ids', ['TEST:ONE', 'TEST:TWO']],
    ['config.instrument_ids', []],
    ['config.instrument_ids', ['lower:invalid']],
  ])('rejects an unadmitted release %s with zero HTTP', async (path, replacement) => {
    const value = releaseReportTargetFixture();
    replace(value.release, path, replacement);
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(getTargetedReleaseReport(value.release, value.target)).rejects.toMatchObject({
      code: 'INVALID_OPTIONS',
      status: 422,
    });
    expect(fetch).not.toHaveBeenCalled();
  });

  it('rejects fixture metadata on an explicitly real release before reading a report', async () => {
    const value = releaseReportTargetFixture();
    const real = directoryRelease(value.release.id, 'XSHG:510300');
    const fetch = vi.fn().mockResolvedValue(directoryResponse(value.reference));
    vi.stubGlobal('fetch', fetch);
    await expect(getTargetedReleaseReport(real, value.target)).rejects.toMatchObject(invalid);
    expect(fetch).toHaveBeenCalledOnce();
    expect(String(fetch.mock.calls[0][0])).toContain('scope=real&instrument_id=XSHG%3A510300');
  });
});

describe('strict thin and report transports', () => {
  for (const stage of ['reference', 'report'] as const) {
    it.each([403, 404, 409, 503])(`${stage} never falls back after HTTP %s`, async (status) => {
      const value = releaseReportTargetFixture();
      const response = new Response('<html>PRIVATE_DRIVER_PASSWORD_AND_TRACE</html>', { status });
      const text = vi.spyOn(response, 'text');
      const json = vi.spyOn(response, 'json');
      const fetch =
        stage === 'report' ? exactReads(value, response) : vi.fn().mockResolvedValue(response);
      vi.stubGlobal('fetch', fetch);
      const error = await getTargetedReleaseReport(value.release, value.target).catch(
        (caught: unknown) => caught,
      );
      expect(error).toBeInstanceOf(Error);
      expect(releaseReportTargetError(error)).not.toContain('PRIVATE');
      expect(releaseReportTargetError(error)).not.toContain('<html>');
      expect(text).not.toHaveBeenCalled();
      expect(json).not.toHaveBeenCalled();
      expect(fetch).toHaveBeenCalledTimes(stage === 'report' ? 2 : 1);
    });

    it.each([
      ['content-type', null],
      ['content-type', 'text/html'],
      ['content-type', 'application/json-private'],
      ['cache-control', null],
      ['cache-control', 'private, max-age=60'],
      ['cache-control', 'x-no-store'],
    ])(`${stage} rejects unsafe header %s=%j`, async (header, value) => {
      const fixture = releaseReportTargetFixture();
      const response = directoryResponse(
        stage === 'reference' ? fixture.reference : fixture.report,
      );
      if (value === null) response.headers.delete(header);
      else response.headers.set(header, value);
      const text = vi.spyOn(response, 'text');
      const fetch =
        stage === 'report' ? exactReads(fixture, response) : vi.fn().mockResolvedValue(response);
      vi.stubGlobal('fetch', fetch);
      await expect(getTargetedReleaseReport(fixture.release, fixture.target)).rejects.toMatchObject(
        invalid,
      );
      expect(text).not.toHaveBeenCalled();
      expect(fetch).toHaveBeenCalledTimes(stage === 'report' ? 2 : 1);
    });

    it(`${stage} rejects a followed redirect even with an apparently matching body`, async () => {
      const value = releaseReportTargetFixture();
      const response = directoryResponse(stage === 'reference' ? value.reference : value.report);
      Object.defineProperty(response, 'redirected', { value: true });
      const fetch =
        stage === 'report' ? exactReads(value, response) : vi.fn().mockResolvedValue(response);
      vi.stubGlobal('fetch', fetch);
      await expect(getTargetedReleaseReport(value.release, value.target)).rejects.toMatchObject(
        invalid,
      );
      expect(fetch).toHaveBeenCalledTimes(stage === 'report' ? 2 : 1);
    });

    it(`${stage} admits an exact 8MiB body but rejects one byte above without substitution`, async () => {
      const value = releaseReportTargetFixture();
      const plain = JSON.stringify(stage === 'reference' ? value.reference : value.report);
      for (const size of [8 * 1024 * 1024, 8 * 1024 * 1024 + 1]) {
        const bytes = plain + ' '.repeat(size - new TextEncoder().encode(plain).length);
        expect(new TextEncoder().encode(bytes).length).toBe(size);
        const response = new Response(bytes, {
          headers: {
            'Content-Type': 'application/json; charset=utf-8',
            'Cache-Control': 'private, no-store',
          },
        });
        const fetch =
          stage === 'report' ? exactReads(value, response) : vi.fn().mockResolvedValue(response);
        if (stage === 'reference')
          fetch
            .mockResolvedValueOnce(response)
            .mockResolvedValueOnce(directoryResponse(value.report));
        vi.stubGlobal('fetch', fetch);
        const result = getTargetedReleaseReport(value.release, value.target);
        if (size === 8 * 1024 * 1024) expect((await result).report).toEqual(value.report);
        else await expect(result).rejects.toMatchObject(invalid);
        expect(fetch).toHaveBeenCalledTimes(
          size > 8 * 1024 * 1024 && stage === 'reference' ? 1 : 2,
        );
      }
    });

    it.each(['', 'not-json', '<html>PRIVATE_BODY</html>'])(
      `${stage} rejects non-JSON success %j`,
      async (body) => {
        const value = releaseReportTargetFixture();
        const response = new Response(body, {
          headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
        });
        const fetch =
          stage === 'report' ? exactReads(value, response) : vi.fn().mockResolvedValue(response);
        vi.stubGlobal('fetch', fetch);
        await expect(getTargetedReleaseReport(value.release, value.target)).rejects.toMatchObject(
          invalid,
        );
        expect(fetch).toHaveBeenCalledTimes(stage === 'report' ? 2 : 1);
      },
    );
  }

  it('maps private network exceptions to a fixed public error without another request', async () => {
    const value = releaseReportTargetFixture();
    const fetch = vi.fn().mockRejectedValue(new Error('PRIVATE_PG_PASSWORD_TRACE'));
    vi.stubGlobal('fetch', fetch);
    const error = await getReleaseBacktestReference(value.release, value.target).catch(
      (caught: unknown) => caught,
    );
    expect(error).toMatchObject({ code: 'UNAVAILABLE' });
    expect(String(error)).not.toContain('PRIVATE');
    expect(releaseReportTargetError(error)).not.toContain('PRIVATE');
    expect(fetch).toHaveBeenCalledOnce();
  });
});

describe('caller cancellation owns both stages and rejects ignored late delivery', () => {
  it('does no HTTP if already cancelled', async () => {
    const value = releaseReportTargetFixture();
    const controller = new AbortController();
    controller.abort();
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(
      getTargetedReleaseReport(value.release, value.target, controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(fetch).not.toHaveBeenCalled();
  });

  it('does not start a report after a cancelled thin fetch resolves anyway', async () => {
    const value = releaseReportTargetFixture();
    const response = deferred<Response>();
    const controller = new AbortController();
    const fetch = vi.fn(() => response.promise);
    vi.stubGlobal('fetch', fetch);
    const pending = getTargetedReleaseReport(value.release, value.target, controller.signal);
    const rejected = expect(pending).rejects.toMatchObject({ name: 'AbortError' });
    controller.abort();
    response.resolve(directoryResponse(value.reference));
    await rejected;
    expect(fetch).toHaveBeenCalledOnce();
  });

  for (const stage of ['reference', 'report'] as const) {
    it.each(['resolve', 'reject'] as const)(
      `${stage} body cancellation preserves AbortError on %s`,
      async (settlement) => {
        const value = releaseReportTargetFixture();
        const body = deferred<string>();
        const response = directoryResponse(stage === 'reference' ? value.reference : value.report);
        const text = vi.fn(() => body.promise);
        Object.defineProperty(response, 'text', { value: text });
        const controller = new AbortController();
        const fetch =
          stage === 'report' ? exactReads(value, response) : vi.fn().mockResolvedValue(response);
        vi.stubGlobal('fetch', fetch);
        const pending = getTargetedReleaseReport(value.release, value.target, controller.signal);
        const rejected = expect(pending).rejects.toMatchObject({ name: 'AbortError' });
        await vi.waitFor(() => expect(text).toHaveBeenCalledOnce());
        controller.abort();
        if (settlement === 'resolve')
          body.resolve(JSON.stringify(stage === 'reference' ? value.reference : value.report));
        else body.reject(new DOMException('Cancelled private body read', 'AbortError'));
        await rejected;
        expect(fetch).toHaveBeenCalledTimes(stage === 'report' ? 2 : 1);
      },
    );
  }

  it('does not admit a report response that ignores its aborted signal', async () => {
    const value = releaseReportTargetFixture();
    const second = deferred<Response>();
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(directoryResponse(value.reference))
      .mockImplementationOnce(() => second.promise);
    vi.stubGlobal('fetch', fetch);
    const controller = new AbortController();
    const pending = getTargetedReleaseReport(value.release, value.target, controller.signal);
    const rejected = expect(pending).rejects.toMatchObject({ name: 'AbortError' });
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    controller.abort();
    second.resolve(directoryResponse(value.report));
    await rejected;
    expect(fetch).toHaveBeenCalledTimes(2);
  });
});
