import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  ApiRuntimeError,
  EXPECTED_API_SCHEMA,
  getApiRuntime,
  parseApiRuntime,
} from './api-runtime';

const originalFetch = globalThis.fetch;
const fixture = () => ({
  contract: 'local-runtime/v2',
  schema_revision: EXPECTED_API_SCHEMA,
  source_fingerprint: 'a'.repeat(64),
  database_target_fingerprint: 'b'.repeat(64),
  access_policy_fingerprint: 'c'.repeat(64),
  api_instance_id: '12345678-1234-4234-8234-123456789abc',
  started_at: '2026-10-21T01:02:03.123456Z',
  scope: 'api_process',
});
const response = (value: unknown = fixture(), headers: HeadersInit = {}) =>
  new Response(JSON.stringify(value), {
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
      ...headers,
    },
  });

afterEach(() => {
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});

describe('manual API process identity contract', () => {
  it('expects the current intraday monitor schema', () => {
    expect(EXPECTED_API_SCHEMA).toBe('0052_intraday_clock_skew');
  });
  it('accepts exact current and different legal schema versions without relabelling hashes', () => {
    expect(parseApiRuntime(fixture())).toEqual(fixture());
    const older = { ...fixture(), schema_revision: '0033_stock_profiles' };
    expect(parseApiRuntime(older)).toEqual(older);
    expect(parseApiRuntime({ ...older, started_at: '2026-10-21T01:02:03+00:00' })).toMatchObject({
      schema_revision: '0033_stock_profiles',
    });
  });

  it.each([null, [], 'local-runtime/v2', 7, true])('rejects nonobjects %j', (value) => {
    expect(() => parseApiRuntime(value)).toThrow(ApiRuntimeError);
  });

  it.each(Object.keys(fixture()))('requires the exact %s field', (key) => {
    const value: Record<string, unknown> = fixture();
    delete value[key];
    expect(() => parseApiRuntime(value)).toThrow('INVALID_RESPONSE');
  });

  it('rejects extra, private and inherited fields', () => {
    expect(() => parseApiRuntime({ ...fixture(), database_url: 'private' })).toThrow();
    const value = Object.assign(Object.create({ scope: 'api_process' }), fixture());
    delete value.scope;
    expect(() => parseApiRuntime(value)).toThrow();
  });

  it.each([
    ['contract', 'local-runtime/v1'],
    ['contract', 'local-runtime/v3'],
    ['scope', 'worker_process'],
    ['schema_revision', '0039'],
    ['schema_revision', '0039_Decision_source_events'],
    ['schema_revision', '0039_decision__source_events'],
    ['schema_revision', '0039_decision_source_events\n'],
    ['schema_revision', 39],
    ['source_fingerprint', 'A'.repeat(64)],
    ['source_fingerprint', 'a'.repeat(63)],
    ['source_fingerprint', null],
    ['database_target_fingerprint', 'b'.repeat(65)],
    ['database_target_fingerprint', true],
    ['access_policy_fingerprint', 'C'.repeat(64)],
    ['access_policy_fingerprint', 'c'.repeat(63)],
    ['access_policy_fingerprint', 'c'.repeat(65)],
    ['access_policy_fingerprint', `${'c'.repeat(63)}\n`],
    ['access_policy_fingerprint', ''],
    ['access_policy_fingerprint', null],
    ['access_policy_fingerprint', true],
    ['api_instance_id', '12345678-1234-4234-8234-123456789ABC'],
    ['api_instance_id', '{12345678-1234-4234-8234-123456789abc}'],
    ['api_instance_id', '12345678123442348234123456789abc'],
    ['started_at', 1792544523],
    ['started_at', '2026-10-21T01:02:03'],
    ['started_at', '2026-10-21T09:02:03+08:00'],
    ['started_at', '2026-10-21T01:02:03-00:00'],
    ['started_at', '2026-02-30T01:02:03Z'],
    ['started_at', '0000-01-01T01:02:03Z'],
    ['started_at', '2026-10-21T01:02:60Z'],
    ['started_at', '2026-10-21T01:02:03.1234567Z'],
  ])('rejects invalid %s = %j', (key, replacement) => {
    expect(() => parseApiRuntime({ ...fixture(), [key]: replacement })).toThrow('INVALID_RESPONSE');
  });

  it('rejects the former seven-field v1 contract without inventing a policy fingerprint', () => {
    const previous: Record<string, unknown> = { ...fixture(), contract: 'local-runtime/v1' };
    delete previous.access_policy_fingerprint;
    expect(() => parseApiRuntime(previous)).toThrow('INVALID_RESPONSE');
  });

  it('retains an opaque policy fingerprint without inferring a login mode or permission', () => {
    const value = { ...fixture(), access_policy_fingerprint: 'd'.repeat(64) };
    expect(parseApiRuntime(value)).toEqual(value);
    expect(Object.keys(parseApiRuntime(value))).toHaveLength(8);
  });
});

describe('manual runtime GET is not a fallback or permission probe', () => {
  it('uses one exact unscope GET, JSON, no store and redirect rejection', async () => {
    const fetcher = vi.fn().mockResolvedValue(response());
    vi.stubGlobal('fetch', fetcher);
    const controller = new AbortController();
    expect(await getApiRuntime(controller.signal)).toEqual(fixture());
    expect(fetcher).toHaveBeenCalledExactlyOnceWith('/api/v1/runtime', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal: controller.signal,
    });
  });

  it.each([301, 302, 403, 404, 500, 503])(
    'rejects HTTP %s without any fallback',
    async (status) => {
      const fetcher = vi.fn().mockResolvedValue(new Response('private server message', { status }));
      vi.stubGlobal('fetch', fetcher);
      await expect(getApiRuntime()).rejects.toMatchObject({ code: 'UNAVAILABLE' });
      expect(fetcher).toHaveBeenCalledTimes(1);
    },
  );

  const invalidHeaders: Record<string, string>[] = [
    { 'Content-Type': 'text/html' },
    { 'Content-Type': 'application/problem+json' },
    { 'Cache-Control': 'max-age=60' },
    { 'Cache-Control': '' },
  ];
  it.each(invalidHeaders)('requires no-store JSON response %j', async (headers) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(fixture(), headers)));
    await expect(getApiRuntime()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });

  it('accepts combined no-store directives but rejects an already followed redirect', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(response(fixture(), { 'Cache-Control': 'private, no-store' })),
    );
    await expect(getApiRuntime()).resolves.toMatchObject({ contract: 'local-runtime/v2' });
    const redirected = response();
    Object.defineProperty(redirected, 'redirected', { value: true });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(redirected));
    await expect(getApiRuntime()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });

  it('does not expose network errors, malformed bodies or oversized responses', async () => {
    const fetcher = vi
      .fn()
      .mockRejectedValueOnce(new Error('postgresql://private-url'))
      .mockResolvedValueOnce(new Response('not-json', { headers: response().headers }))
      .mockResolvedValueOnce(response({ ...fixture(), extra: 'x'.repeat(8192) }));
    vi.stubGlobal('fetch', fetcher);
    await expect(getApiRuntime()).rejects.toThrow(/^UNAVAILABLE$/);
    await expect(getApiRuntime()).rejects.toThrow(/^INVALID_RESPONSE$/);
    await expect(getApiRuntime()).rejects.toThrow(/^INVALID_RESPONSE$/);
  });

  it('never starts an aborted request and rejects a late fetch or body after abort', async () => {
    const controller = new AbortController();
    controller.abort();
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(getApiRuntime(controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
    expect(fetcher).not.toHaveBeenCalled();
    for (const phase of ['fetch', 'body']) {
      const next = new AbortController();
      const result = response();
      if (phase === 'body')
        vi.spyOn(result, 'text').mockImplementation(async () => {
          next.abort();
          return JSON.stringify(fixture());
        });
      fetcher.mockImplementation(async () => {
        if (phase === 'fetch') next.abort();
        return result;
      });
      await expect(getApiRuntime(next.signal)).rejects.toMatchObject({ name: 'AbortError' });
    }
  });
});
