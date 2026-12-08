import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  admitReleaseDirectoryPage,
  getReleaseAccounts,
  getReleaseBacktests,
  parseReleaseAccounts,
  parseReleaseBacktests,
  releaseDirectoryMicros,
} from './release-directory-api';
import {
  directoryCursor,
  directoryRelease,
  directoryResponse,
  directoryToken,
  installReleaseDirectoryCrypto,
  releaseAccountsFixture,
  releaseBacktestsFixture,
} from './release-directory.test-support';

beforeEach(() => installReleaseDirectoryCrypto(vi.stubGlobal));
afterEach(() => vi.unstubAllGlobals());
const release = directoryRelease();
function replace(value: unknown, path: string, replacement: unknown) {
  const fields = path.split('.');
  let current = value as Record<string, unknown>;
  for (const key of fields.slice(0, -1)) current = current[key] as Record<string, unknown>;
  current[fields.at(-1)!] = replacement;
}
function alteredContext(value: string, path: string, replacement: unknown) {
  const body = JSON.parse(Buffer.from(value, 'base64url').toString()) as unknown;
  replace(body, path, replacement);
  return directoryToken(body);
}
describe('exact release directories', () => {
  it('admits a full 20+1 prefix with original raw context/cursor and full identifiers', async () => {
    const first = await parseReleaseAccounts(releaseAccountsFixture(), release);
    const request = { context: first.context, cursor: first.next_cursor! };
    const next = await parseReleaseAccounts(
      releaseAccountsFixture(release, 21, 20),
      release,
      request,
    );
    expect(admitReleaseDirectoryPage([first], next, request)).toBe(next);
    expect(first.items).toHaveLength(20);
    expect(next.items[0].account_id).toBe('30000000-0000-4000-8000-000000000001');
    expect(next.next_cursor).toBeNull();
  });
  it('admits explicit empty and real scopes without converting unavailable into zero', async () => {
    expect(
      (await parseReleaseAccounts(releaseAccountsFixture(release, 0), release)).total_count,
    ).toBe(0);
    const real = directoryRelease(release.id, 'XSHG:510300');
    expect((await parseReleaseAccounts(releaseAccountsFixture(real, 1), real)).scope).toBe('real');
  });
  it.each([
    ['extra', true],
    ['contract', 'strategy-release-backtests/v1'],
    ['release_id', '20000000-0000-4000-8000-000000000002'],
    ['instrument_id', 'TEST:OTHER'],
    ['scope', 'real'],
    ['config_hash', 'e'.repeat(64)],
    ['code_hash', 'e'.repeat(64)],
    ['checked_at', '2026-02-31T00:00:00Z'],
    ['checked_at', '2026-10-24T04:00:00.0000001Z'],
    ['checked_at', '2026-10-24T12:00:00+08:00'],
    ['include_archived', false],
    ['simulation_enabled', true],
    ['total_count', 20],
    ['next_cursor', null],
    ['items.0.account_id', 'broken-id'],
    ['items.0.account_id', '30000000-0000-4000-8000-000000000020'],
    ['items.0.name', ''],
    ['items.0.extra', 1],
    ['items.0.scope', 'real'],
    ['items.0.instrument_id', 'TEST:OTHER'],
    ['items.0.currency', 'CNY '],
    ['items.0.created_at', '2026-10-24T04:00:00.000002Z'],
    ['items.0.created_at', '2026-09-01T00:00:00Z'],
    ['items.0.archived', 'false'],
    ['items.0.release_archived', 0],
    ['items.0.release.extra', true],
    ['items.0.release.id', '20000000-0000-4000-8000-000000000002'],
    ['items.0.release.version', 2],
    ['items.0.release.algorithm_id', 'price-momentum'],
    ['items.0.release.published_at', '2026-09-16T11:00:00.000001Z'],
    ['items.0.release.config_hash', 'e'.repeat(64)],
  ])('rejects closed account DTO corruption %s=%j', async (path, replacement) => {
    const body = releaseAccountsFixture();
    replace(body, path, replacement);
    await expect(parseReleaseAccounts(body, release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each([
    ['version', 2],
    ['kind', 'release_backtests'],
    ['database', 'private'],
    ['identity.scope', 'real'],
    ['identity.include_archived', false],
    ['identity.extra', 1],
    ['limit', 10],
    ['members_count', 20],
    ['members_hash', 'bad'],
    ['extra', true],
  ])('rejects canonical but incorrectly bound context %s', async (path, replacement) => {
    const body = releaseAccountsFixture();
    body.context = alteredContext(body.context, path, replacement);
    await expect(parseReleaseAccounts(body, release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each(['!', 'e30=', 'e30', 'AA', 'a'.repeat(2049)])(
    'rejects invalid/noncanonical tokens %s',
    async (value) => {
      const body = releaseAccountsFixture();
      body.context = value;
      await expect(parseReleaseAccounts(body, release)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    },
  );
  it('rejects noncanonical JSON order, duplicate keys and padding without normalizing tokens', async () => {
    const original = releaseAccountsFixture();
    const parsed = JSON.parse(Buffer.from(original.context, 'base64url').toString()) as Record<
      string,
      unknown
    >;
    for (const context of [
      Buffer.from(JSON.stringify(Object.fromEntries(Object.entries(parsed).reverse()))).toString(
        'base64url',
      ),
      Buffer.from(
        '{"version":1,' + Buffer.from(original.context, 'base64url').toString().slice(1),
      ).toString('base64url'),
      original.context + '=',
    ])
      await expect(parseReleaseAccounts({ ...original, context }, release)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
  });
  it.each([0, 1, 19, 21, 40, -20])('rejects impossible next cursor offset %s', async (offset) => {
    const body = releaseAccountsFixture();
    body.next_cursor = directoryCursor(body.context, offset);
    await expect(parseReleaseAccounts(body, release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('rejects a cursor hash from another original context and a truncated first page', async () => {
    const body = releaseAccountsFixture();
    body.next_cursor = directoryCursor(releaseBacktestsFixture().context, 20);
    await expect(parseReleaseAccounts(body, release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    const short = releaseAccountsFixture();
    short.items.pop();
    await expect(parseReleaseAccounts(short, release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('rejects within/across-page wrong order and duplicate members rather than deduplicating', async () => {
    const body = releaseAccountsFixture();
    body.items.reverse();
    await expect(parseReleaseAccounts(body, release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    const first = await parseReleaseAccounts(releaseAccountsFixture(), release);
    const request = { context: first.context, cursor: first.next_cursor! };
    const next = await parseReleaseAccounts(
      releaseAccountsFixture(release, 21, 20),
      release,
      request,
    );
    next.items[0] = first.items[0];
    expect(() => admitReleaseDirectoryPage([first], next, request)).toThrow('INVALID_RESPONSE');
  });
  it('compares UTC clocks at exact microsecond precision without rewriting the originals', async () => {
    expect(releaseDirectoryMicros('2026-10-24T04:00:00.000001Z')).toBe(
      releaseDirectoryMicros('2026-10-24T04:00:00.000001+00:00'),
    );
    expect(releaseDirectoryMicros('2026-10-24T04:00:00.0000001Z')).toBeNull();
    const body = releaseAccountsFixture(release, 1);
    body.items[0].created_at = body.checked_at;
    expect((await parseReleaseAccounts(body, release)).items[0].created_at).toBe(body.checked_at);
    body.checked_at = '2026-10-24T04:00:00.000000Z';
    await expect(parseReleaseAccounts(body, release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('admits mutable backtest states and preserves exact decimal strings without rounding', async () => {
    const body = releaseBacktestsFixture(release, 1);
    body.items[0].initial_cash = '10000000000000000.0100';
    expect((await parseReleaseBacktests(body, release)).items[0].initial_cash).toBe(
      '10000000000000000.0100',
    );
    body.items[0].status = 'running';
    body.items[0].report_id = null;
    expect((await parseReleaseBacktests(body, release)).items[0].status).toBe('running');
  });
  it.each([
    ['items.0.extra', 1],
    ['items.0.id', 'BAD'],
    ['items.0.release_id', '20000000-0000-4000-8000-000000000002'],
    ['items.0.instrument_id', 'TEST:OTHER'],
    ['items.0.data_mode', 'real'],
    ['items.0.kind', 'simulation'],
    ['items.0.status', 'completed'],
    ['items.0.reason_code', 'secret://driver'],
    ['items.0.attempt', true],
    ['items.0.report_id', 'bad-hash'],
    ['items.0.report_id', null],
    ['items.0.initial_cash', '0'],
    ['items.0.initial_cash', '-1'],
    ['items.0.initial_cash', '1e5'],
    ['items.0.initial_cash', 100],
    ['items.0.updated_at', '2026-10-23T12:00:00.000000Z'],
    ['items.0.end_at', '2026-08-01T08:00:00Z'],
  ])('rejects closed exact backtest corruption %s=%j', async (path, replacement) => {
    const body = releaseBacktestsFixture(release, 1);
    replace(body, path, replacement);
    await expect(parseReleaseBacktests(body, release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('binds every request to the exact release, scope, instrument and original cursor', async () => {
    const first = releaseAccountsFixture();
    const request = { context: first.context, cursor: first.next_cursor! };
    const fetch = vi
      .fn()
      .mockResolvedValue(directoryResponse(releaseAccountsFixture(release, 21, 20)));
    vi.stubGlobal('fetch', fetch);
    await getReleaseAccounts(release, request);
    const url = new URL(fetch.mock.calls[0][0], 'http://localhost');
    expect(url.pathname).toBe(`/api/v1/strategies/releases/${release.id}/accounts`);
    expect(Object.fromEntries(url.searchParams)).toEqual({
      scope: 'fixture',
      instrument_id: release.config.instrument_ids[0],
      limit: '20',
      include_archived: 'true',
      ...request,
    });
    expect(fetch.mock.calls[0][1]).toMatchObject({
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
    });
  });
  it('uses the dedicated backtest directory, never the global datasets or task writer', async () => {
    const fetch = vi.fn().mockResolvedValue(directoryResponse(releaseBacktestsFixture(release, 0)));
    vi.stubGlobal('fetch', fetch);
    await getReleaseBacktests(release);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(String(fetch.mock.calls[0][0])).toContain(`/releases/${release.id}/backtests?`);
  });
  it.each([403, 404, 409, 422, 503])(
    'keeps HTTP %s errors static and never renders remote messages',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi
          .fn()
          .mockResolvedValue(
            directoryResponse(
              { detail: { code: 'PRIVATE_DRIVER_SECRET', message: 'secret://driver' } },
              status,
            ),
          ),
      );
      await expect(getReleaseAccounts(release)).rejects.toMatchObject({ status });
      await expect(getReleaseAccounts(release)).rejects.not.toHaveProperty(
        'message',
        expect.stringContaining('PRIVATE'),
      );
    },
  );
  it('rejects invalid options and an already aborted read before fetching', async () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(getReleaseAccounts(release, { context: '' })).rejects.toMatchObject({
      code: 'INVALID_OPTIONS',
    });
    const controller = new AbortController();
    controller.abort();
    await expect(getReleaseAccounts(release, undefined, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetch).not.toHaveBeenCalled();
  });
  it.each([200, 403])(
    'does not accept/report a cancelled late HTTP %s response',
    async (status) => {
      const controller = new AbortController();
      const response = directoryResponse(releaseAccountsFixture(release, 1), status);
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => {
          controller.abort();
          return response;
        }),
      );
      await expect(getReleaseAccounts(release, undefined, controller.signal)).rejects.toMatchObject(
        { name: 'AbortError' },
      );
    },
  );
  it('rejects missing no-store, a bad body and a mismatched raw context', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify(releaseAccountsFixture()), {
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );
    await expect(getReleaseAccounts(release)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(directoryResponse({})));
    await expect(getReleaseAccounts(release)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    const old = releaseAccountsFixture();
    const changed = releaseAccountsFixture(release, 22, 20);
    await expect(
      parseReleaseAccounts(changed, release, { context: old.context, cursor: old.next_cursor! }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('does not admit a cancelled body after HTTP 200 headers arrived', async () => {
    const controller = new AbortController();
    const response = directoryResponse(releaseAccountsFixture(release, 1));
    vi.spyOn(response, 'text').mockImplementation(async () => {
      controller.abort();
      return JSON.stringify(releaseAccountsFixture(release, 1));
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    await expect(getReleaseAccounts(release, undefined, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
  it('rejects body failures and oversized bodies without substituting records', async () => {
    const response = directoryResponse(releaseAccountsFixture(release, 1));
    vi.spyOn(response, 'text').mockRejectedValue(new Error('PRIVATE_BODY_FAILURE'));
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    await expect(getReleaseAccounts(release)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
      message: 'RELEASE_DIRECTORY_INVALID_RESPONSE',
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(' '.repeat(8 * 1024 * 1024 + 1), {
          headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
        }),
      ),
    );
    await expect(getReleaseAccounts(release)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('rejects wrong cursor echoes, regressing clocks and premature cross-page completion', async () => {
    const first = await parseReleaseBacktests(releaseBacktestsFixture(), release);
    const request = { context: first.context, cursor: first.next_cursor! };
    const next = await parseReleaseBacktests(
      releaseBacktestsFixture(release, 21, 20),
      release,
      request,
    );
    expect(() =>
      admitReleaseDirectoryPage([first], next, { ...request, cursor: 'wrong' }),
    ).toThrow();
    expect(() =>
      admitReleaseDirectoryPage(
        [first],
        { ...next, checked_at: '2026-10-24T04:00:00.000000Z' },
        request,
      ),
    ).toThrow();
    expect(() => admitReleaseDirectoryPage([first], { ...next, items: [] }, request)).toThrow();
  });
});
