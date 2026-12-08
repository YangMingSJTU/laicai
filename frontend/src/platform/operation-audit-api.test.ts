import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { admitApiAccess, configureApiAccess, retireApiAccess } from './api-fetch';
import {
  getOperationAuditPage,
  operationAuditUtc,
  OPERATION_AUDIT_ACTIONS,
  parseOperationAuditPage,
  validateOperationAuditPages,
  type OperationAuditPage,
} from './operation-audit-api';
import {
  operationAuditCrypto,
  operationPage,
  operationPageRecords,
  operationRecord,
  operationResponse,
  pendingOperationResponse,
  sealOperationRecord,
} from './operation-audit.test-support';

const all = { scope: 'real', kind: 'all' } as const;
beforeEach(() => {
  configureApiAccess(false);
  vi.stubGlobal('crypto', operationAuditCrypto);
});
afterEach(() => {
  configureApiAccess(false);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('operation audit closed records and non-dense membership', () => {
  it('admits a genuine 20+2 fixed prefix with gaps, preserving watermark/member count distinction', async () => {
    const first = await parseOperationAuditPage(operationPage(), all);
    const next = await parseOperationAuditPage(operationPage(22, 20), all, first);
    await expect(validateOperationAuditPages([first, next])).resolves.toBeUndefined();
    expect(first.watermark.ordinal).toBe(1000);
    expect(first.member_count).toBe(22);
    expect(next.items.map((item) => item.ordinal)).toEqual([940, 937]);
    expect(next.next_cursor).toBeNull();
  });
  it('allows a filtered first row below the shared head and a filtered empty result with nonzero membership', async () => {
    const filter = { scope: 'real', kind: 'account' } as const;
    const page = await parseOperationAuditPage(operationPage(22, 0, 'real', 'account'), filter);
    expect(page.items).toHaveLength(11);
    expect(page.items[0].ordinal).toBeLessThan(page.watermark.ordinal);
    const empty = operationPageRecords([operationRecord(999)], 0, 'real', 'account');
    expect((await parseOperationAuditPage(empty, filter)).items).toEqual([]);
    expect(empty.member_count).toBe(1);
    expect(empty.watermark.ordinal).toBe(999);
  });
  it.each(OPERATION_AUDIT_ACTIONS)(
    'binds action/object/version semantics without inventing a previous version: %s',
    async (action) => {
      const item = operationRecord(999, 'real', action);
      const page = await parseOperationAuditPage(operationPageRecords([item]), all);
      expect(page.items[0]).toEqual(item);
      if (!['strategy.publish', 'strategy.copy'].includes(action))
        expect(item.before_version).toBeNull();
    },
  );
  it('preserves benchmark version kind while exposing only the paired visible account identifier', async () => {
    const item = operationRecord(999, 'fixture', 'account.confirm');
    item.object.kind = 'benchmark';
    item.after_version.kind = 'benchmark_revision';
    const sealed = sealOperationRecord(item);
    const page = await parseOperationAuditPage(operationPageRecords([sealed]), {
      scope: 'fixture',
      kind: 'all',
    });
    expect(page.items[0].object.id).toBe(sealed.after_version.object_id);
    expect(page.items[0].after_version.kind).toBe('benchmark_revision');
  });
  it('retains independent business/PG clocks even when they cross each other or the application snapshot clock', async () => {
    const item = operationRecord(999);
    item.occurred_at = '2026-10-27T02:01:00.000003+00:00';
    item.recorded_at = '2026-10-27T02:02:00.000001+00:00';
    const page = await parseOperationAuditPage(
      operationPageRecords([sealOperationRecord(item)]),
      all,
    );
    expect(page.items[0].recorded_at).toBe(item.recorded_at);
    expect(
      operationAuditUtc('2026-10-27T02:00:00.000002Z').micros -
        operationAuditUtc('2026-10-27T02:00:00.000001Z').micros,
    ).toBe(1n);
  });
  it('normalizes UTC spelling to the producer hash representation without rounding', async () => {
    const page = operationPage(1);
    page.items[0].occurred_at = page.items[0].occurred_at.replace('+00:00', 'Z');
    page.checked_at = page.checked_at.replace('+00:00', 'Z');
    expect((await parseOperationAuditPage(page, all)).items[0].occurred_at).toMatch(
      /\.000003\+00:00$/,
    );
  });
  const invalidCases: [string, (page: OperationAuditPage) => void][] = [
    ['page secret', (p) => Object.assign(p, { password: 'PRIVATE' })],
    ['actor secret', (p) => Object.assign(p.items[0].actor, { cookie: 'PRIVATE' })],
    ['original key', (p) => Object.assign(p.items[0], { idempotency_key: 'PRIVATE' })],
    [
      'missing null-before',
      (p) => {
        Reflect.deleteProperty(p.items[0], 'before_version');
      },
    ],
    [
      'inferred before',
      (p) => {
        p.items[0].before_version = { ...p.items[0].after_version, value: 2 };
      },
    ],
    [
      'wrong after object',
      (p) => {
        p.items[0].after_version.object_id = '10000000-0000-4000-8000-000000000000';
      },
    ],
    [
      'wrong after kind',
      (p) => {
        p.items[0].after_version.kind = 'account_revision';
      },
    ],
    [
      'zero strategy version',
      (p) => {
        p.items[0].after_version.value = 0;
      },
    ],
    [
      'wrong actor channel',
      (p) => {
        p.items[0].actor.channel = 'local_program';
      },
    ],
    [
      'wrong validation reason',
      (p) => {
        p.items[0].reason = 'validation_result_saved';
      },
    ],
    [
      'record hash',
      (p) => {
        p.items[0].id = 'f'.repeat(64);
      },
    ],
    [
      'bad source reference',
      (p) => {
        p.items[0].source_ref = 'ORIGINAL_KEY';
      },
    ],
    [
      'wrong record scope',
      (p) => {
        p.items[0].scope = 'fixture';
      },
    ],
    [
      'wrong filter',
      (p) => {
        p.kind = 'account';
      },
    ],
    [
      'too many rows',
      (p) => {
        p.items.push(p.items[0]);
      },
    ],
    [
      'unsafe ordinal',
      (p) => {
        p.watermark.ordinal = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'negative zero',
      (p) => {
        p.member_count = -0;
      },
    ],
    [
      'watermark zero/nonempty',
      (p) => {
        p.watermark.ordinal = 0;
      },
    ],
    [
      'count above ordinal',
      (p) => {
        p.member_count = 1001;
      },
    ],
    [
      'more short page',
      (p) => {
        p.items.pop();
      },
    ],
    [
      'missing cursor',
      (p) => {
        p.next_cursor = null;
      },
    ],
    [
      'bad cursor alphabet',
      (p) => {
        p.next_cursor = 'https://private/';
      },
    ],
    [
      'unsupported coverage',
      (p) => {
        Object.assign(p, { coverage: 'all_user_activity' });
      },
    ],
    [
      'expired',
      (p) => {
        p.checked_at = p.expires_at;
      },
    ],
    [
      'extended TTL',
      (p) => {
        p.expires_at = '2026-10-27T02:16:00.123456+00:00';
      },
    ],
    [
      'invalid day',
      (p) => {
        p.snapshot_at = '2026-02-29T02:00:00+00:00';
      },
    ],
  ];
  it.each(invalidCases)('rejects %s', async (_label, mutate) => {
    const page = operationPage();
    mutate(page);
    await expect(parseOperationAuditPage(page, all)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each(['member_hash', 'member_count', 'snapshot_at', 'watermark'] as const)(
    'rejects changed continuation %s',
    async (field) => {
      const first = await parseOperationAuditPage(operationPage(), all),
        next = operationPage(22, 20);
      if (field === 'member_hash') next.member_hash = 'e'.repeat(64);
      else if (field === 'member_count') next.member_count++;
      else if (field === 'snapshot_at') next.snapshot_at = '2026-10-27T02:00:00.123455+00:00';
      else next.watermark.head_id = 'e'.repeat(64);
      await expect(parseOperationAuditPage(next, all, first)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    },
  );
  it('rejects duplicate/out-of-order continuation members and mismatched complete membership', async () => {
    const first = await parseOperationAuditPage(operationPage(), all),
      next = operationPage(22, 20);
    next.items[0] = first.items[0];
    await expect(parseOperationAuditPage(next, all, first)).rejects.toThrow('INVALID_RESPONSE');
    const complete = operationPage(1);
    complete.member_hash = 'e'.repeat(64);
    await expect(parseOperationAuditPage(complete, all)).rejects.toThrow('INVALID_RESPONSE');
    const final = await parseOperationAuditPage(operationPage(22, 20), all, first);
    await expect(validateOperationAuditPages([first, { ...final, items: [] }])).rejects.toThrow(
      'INVALID_RESPONSE',
    );
  });
});

describe('operation audit read-only transport', () => {
  it('withdraws protected reads when access is closed or a body finishes after logout', async () => {
    configureApiAccess(true);
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(getOperationAuditPage(all)).rejects.toMatchObject({ code: 'WITHDRAWN' });
    expect(fetcher).not.toHaveBeenCalled();
    const lease = admitApiAccess('a'.repeat(64), performance.now() + 60000, vi.fn());
    const response = operationResponse(operationPage(1));
    let finish!: (body: string) => void;
    vi.spyOn(response, 'text').mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    fetcher.mockResolvedValue(response);
    const reading = getOperationAuditPage(all);
    await vi.waitFor(() => expect(response.text).toHaveBeenCalledOnce());
    retireApiAccess(lease);
    finish(JSON.stringify(operationPage(1)));
    await expect(reading).rejects.toMatchObject({ code: 'WITHDRAWN' });
  });
  it('uses only the exact GET filters/20 and original cursor, with no source key or write', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(operationResponse())
      .mockResolvedValueOnce(operationResponse(operationPage(22, 20)));
    vi.stubGlobal('fetch', fetcher);
    const first = await getOperationAuditPage(all);
    await getOperationAuditPage(all, undefined, first.page);
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
      '/api/v1/system/operation-audit?scope=real&kind=all&limit=20',
      '/api/v1/system/operation-audit?scope=real&kind=all&limit=20&cursor=closed_cursor_real_all_20',
    ]);
    for (const [, init] of fetcher.mock.calls)
      expect(init).toMatchObject({
        method: 'GET',
        cache: 'no-store',
        redirect: 'error',
        headers: { Accept: 'application/json' },
      });
  });
  it.each([
    [403, 'FORBIDDEN'],
    [404, 'WITHDRAWN'],
    [400, 'CONTEXT_CHANGED'],
    [409, 'CONTEXT_CHANGED'],
    [422, 'CONTEXT_CHANGED'],
    [503, 'UNAVAILABLE'],
  ] as const)('maps %s without reading or rendering private error text', async (status, code) => {
    const response = new Response('PRIVATE_COOKIE_OR_KEY', { status });
    const text = vi.spyOn(response, 'text');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    await expect(getOperationAuditPage(all)).rejects.toMatchObject({ code, message: code });
    expect(text).not.toHaveBeenCalled();
  });
  it.each(['content-type', 'cache-control', 'x-content-type-options'])(
    'rejects missing %s',
    async (key) => {
      const response = operationResponse();
      response.headers.delete(key);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(getOperationAuditPage(all)).rejects.toThrow('INVALID_RESPONSE');
    },
  );
  it.each([
    'duplicate',
    'escaped duplicate',
    'nested duplicate',
    'fractional integer',
    'oversized',
  ])('rejects raw %s', async (failure) => {
    let body = JSON.stringify(operationPage(1));
    if (failure === 'duplicate')
      body = body.replace('"member_count":1', '"member_count":1,"member_count":1');
    if (failure === 'escaped duplicate')
      body = body.replace('"member_count":1', '"member_count":1,"member_\\u0063ount":1');
    if (failure === 'nested duplicate') body = body.replace('"value":3', '"value":3,"value":3');
    if (failure === 'fractional integer')
      body = body.replace('"member_count":1', '"member_count":1.0');
    if (failure === 'oversized') body = ' '.repeat(131073) + body;
    const response = operationResponse();
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response(body, { headers: response.headers })),
    );
    await expect(getOperationAuditPage(all)).rejects.toThrow('INVALID_RESPONSE');
  });
  it('never reads after cancellation and rejects a late noncooperative response', async () => {
    const pending = pendingOperationResponse(),
      controller = new AbortController();
    const fetcher = vi.fn().mockReturnValue(pending.promise);
    vi.stubGlobal('fetch', fetcher);
    const request = getOperationAuditPage(all, controller.signal);
    controller.abort();
    pending.resolve(operationResponse());
    await expect(request).rejects.toMatchObject({ name: 'AbortError' });
    await expect(getOperationAuditPage(all, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
});
