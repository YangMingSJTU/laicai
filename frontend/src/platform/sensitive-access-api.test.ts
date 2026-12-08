import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { admitApiAccess, configureApiAccess, retireApiAccess } from './api-fetch';
import {
  accessAuditUtc,
  getAccessAuditPage,
  parseAccessAuditPage,
  validateAccessAuditPages,
  type AccessAuditEvent,
} from './sensitive-access-api';
import {
  accessAuditCrypto,
  accessPage,
  accessRecord,
  accessRecords,
  accessResponse,
  pendingAccessResponse,
  sealAccessRecord,
} from './sensitive-access.test-support';
beforeEach(() => {
  configureApiAccess(false);
  vi.stubGlobal('crypto', accessAuditCrypto);
});
afterEach(() => {
  configureApiAccess(false);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('application access decisions and complete fixed membership', () => {
  it('rejects a resealed array action even when the unavailable reason permits either action', async () => {
    const row = accessRecord(1000, {
      outcome: 'unavailable',
      reason: 'ACCESS_RUNTIME_UNAVAILABLE',
      actor: { kind: 'unauthenticated_request', channel: 'http' },
    });
    Object.assign(row.event, { action: ['access.logout'] });
    const sealed = sealAccessRecord(row);
    await expect(
      parseAccessAuditPage(accessPage(1, 0, 'all', [sealed]), 'all'),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });

  it('admits gapped20+2 and independent application/PG/reading clocks without density or time-order inference', async () => {
    const first = await parseAccessAuditPage(accessPage(), 'all');
    const last = await parseAccessAuditPage(accessPage(22, 20), 'all', first);
    await expect(validateAccessAuditPages([first, last])).resolves.toBeUndefined();
    expect(first.member_count).toBe(22);
    expect(first.watermark.ordinal).toBe(1000);
    expect(last.items.at(-1)!.ordinal).toBe(937);
    expect(first.items[0].event.occurred_at > first.snapshot_at).toBe(true);
    expect(first.items[0].event.occurred_at > first.items[0].recorded_at).toBe(true);
  });
  it('admits filtered-empty/nonzero head and filtered first below head, retaining the complete member commitment', async () => {
    const allLogin = accessRecords().map((row) => accessRecord(row.ordinal));
    const empty = await parseAccessAuditPage(accessPage(22, 0, 'logout', allLogin), 'logout');
    expect(empty.items).toHaveLength(0);
    expect(empty.member_count).toBe(22);
    const logout = await parseAccessAuditPage(accessPage(22, 0, 'logout'), 'logout');
    expect(logout.items).toHaveLength(11);
    expect(logout.items[0].ordinal).toBeLessThan(logout.watermark.ordinal);
  });
  it.each([
    ['access.login', 'session_created', 'ACCESS_SESSION_CREATED'],
    ['access.logout', 'logout_processed', 'ACCESS_LOGOUT_PROCESSED'],
    ['access.login', 'unavailable', 'ACCESS_LOGIN_UNAVAILABLE'],
    ['access.logout', 'unavailable', 'ACCESS_RUNTIME_UNAVAILABLE'],
    ['access.login', 'rejected', 'ACCESS_LOGIN_REJECTED'],
    ['access.login', 'rejected', 'ACCESS_LOGIN_THROTTLED'],
    ['access.logout', 'rejected', 'ACCESS_CSRF_REJECTED'],
    ...[
      'ACCESS_DISABLED',
      'ACCESS_REQUEST_REJECTED',
      'ACCESS_REQUEST_TIMED_OUT',
      'ACCESS_ORIGIN_REJECTED',
      'ACCESS_AUTHENTICATION_REQUIRED',
    ].map((reason) => ['access.logout', 'rejected', reason]),
  ])('admits original decision pair%s/%s/%s', async (action, outcome, reason) => {
    const successful = outcome === 'session_created' || outcome === 'logout_processed';
    const row = accessRecord(1000, {
      action,
      outcome,
      reason,
      actor: {
        kind: successful ? 'authenticated_single_user' : 'unauthenticated_request',
        channel: 'http',
      },
    } as Partial<AccessAuditEvent>);
    const result = await parseAccessAuditPage(accessPage(1, 0, 'all', [row]), 'all');
    expect(result.items[0]).toEqual(row);
  });
  it.each([
    [
      'extra secret',
      (v: ReturnType<typeof accessPage>) => Object.assign(v, { password: 'PRIVATE' }),
    ],
    [
      'business contract',
      (v: ReturnType<typeof accessPage>) => {
        Object.assign(v, { contract: 'operation-audit/v1' });
      },
    ],
    [
      'fixture scope',
      (v: ReturnType<typeof accessPage>) => {
        Object.assign(v, { scope: 'fixture' });
      },
    ],
    [
      'wrong filter',
      (v: ReturnType<typeof accessPage>) => {
        v.action = 'login';
      },
    ],
    [
      'bad coverage',
      (v: ReturnType<typeof accessPage>) => {
        Object.assign(v, { coverage: 'all_system_activity' });
      },
    ],
    [
      'fractional count',
      (v: ReturnType<typeof accessPage>) => {
        v.member_count = 22.5;
      },
    ],
    [
      'negative zero',
      (v: ReturnType<typeof accessPage>) => {
        v.watermark.ordinal = -0;
      },
    ],
    [
      'bad cursor',
      (v: ReturnType<typeof accessPage>) => {
        v.next_cursor = 'private?token';
      },
    ],
    [
      'more with19',
      (v: ReturnType<typeof accessPage>) => {
        v.items.pop();
      },
    ],
    [
      'clock extra TTL',
      (v: ReturnType<typeof accessPage>) => {
        v.expires_at = '2026-10-27T04:16:00.123456Z';
      },
    ],
    [
      'expired',
      (v: ReturnType<typeof accessPage>) => {
        v.checked_at = v.expires_at;
      },
    ],
    [
      'bad date',
      (v: ReturnType<typeof accessPage>) => {
        v.snapshot_at = '2026-02-30T04:00:00Z';
      },
    ],
    [
      'record extra',
      (v: ReturnType<typeof accessPage>) => {
        Object.assign(v.items[0], { source_ref: 'a'.repeat(64) });
      },
    ],
    [
      'record bad hash',
      (v: ReturnType<typeof accessPage>) => {
        v.items[0].id = 'a'.repeat(64);
      },
    ],
    [
      'event extra',
      (v: ReturnType<typeof accessPage>) => {
        Object.assign(v.items[0].event, { csrf_token: 'PRIVATE' });
      },
    ],
    [
      'wrong actor',
      (v: ReturnType<typeof accessPage>) => {
        v.items[0].event.actor.kind = 'unauthenticated_request';
      },
    ],
    [
      'wrong channel',
      (v: ReturnType<typeof accessPage>) => {
        Object.assign(v.items[0].event.actor, { channel: 'local_program' });
      },
    ],
    [
      'inferred version',
      (v: ReturnType<typeof accessPage>) => {
        Object.assign(v.items[0].event, { before_version: 0 });
      },
    ],
    [
      'bad instance',
      (v: ReturnType<typeof accessPage>) => {
        v.items[0].event.object.id = 'hidden-session';
      },
    ],
    [
      'wrong reason',
      (v: ReturnType<typeof accessPage>) => {
        v.items[0].event.reason = 'ACCESS_LOGIN_REJECTED';
      },
    ],
    [
      'wrong outcome',
      (v: ReturnType<typeof accessPage>) => {
        v.items[0].event.outcome = 'logout_processed';
      },
    ],
    [
      'bad context',
      (v: ReturnType<typeof accessPage>) => {
        v.items[0].event.context.schema_revision = 'PRIVATE';
      },
    ],
    [
      'bad occurrence',
      (v: ReturnType<typeof accessPage>) => {
        v.items[0].event.occurrence_id = 'A'.repeat(32);
      },
    ],
  ] as const)('rejects %s before any record is retained', async (_name, mutate) => {
    const value = accessPage();
    mutate(value);
    await expect(parseAccessAuditPage(value, 'all')).rejects.toThrow('INVALID_RESPONSE');
  });
  it('normalizes legal UTC spellings before checking public record hashes, including historical schema context', async () => {
    const row = accessRecord();
    row.event.context.schema_revision = '0049_operation_audit';
    const sealed = sealAccessRecord(row);
    sealed.event.occurred_at = sealed.event.occurred_at.replace('+00:00', 'Z');
    const result = await parseAccessAuditPage(accessPage(1, 0, 'all', [sealed]), 'all');
    expect(result.items[0].event.occurred_at).toMatch(/\+00:00$/);
    expect(accessAuditUtc('2026-10-27T04:00:00.1Z').canonical).toBe(
      '2026-10-27T04:00:00.100000+00:00',
    );
  });
  it('rejects continuation member drift and complete-prefix hash disagreement', async () => {
    const first = await parseAccessAuditPage(accessPage(), 'all');
    for (const key of ['member_hash', 'snapshot_at', 'watermark'] as const) {
      const next = accessPage(22, 20);
      if (key === 'member_hash') next.member_hash = 'c'.repeat(64);
      if (key === 'snapshot_at') {
        next.snapshot_at = '2026-10-27T03:59:00.123456Z';
        next.expires_at = '2026-10-27T04:14:00.123456Z';
      }
      if (key === 'watermark') next.watermark.ordinal++;
      await expect(parseAccessAuditPage(next, 'all', first)).rejects.toThrow('INVALID_RESPONSE');
    }
    const tail = await parseAccessAuditPage(accessPage(22, 20), 'all', first);
    await expect(validateAccessAuditPages([first, { ...tail, items: [] }])).rejects.toThrow(
      'INVALID_RESPONSE',
    );
    const complete = accessPage(1);
    complete.member_hash = 'c'.repeat(64);
    await expect(parseAccessAuditPage(complete, 'all')).rejects.toThrow('INVALID_RESPONSE');
  });
});
describe('explicit read-only protected transport', () => {
  it('sends only action/20/original cursor; application scope is never a query parameter', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(accessResponse())
      .mockResolvedValueOnce(accessResponse(accessPage(22, 20)));
    vi.stubGlobal('fetch', fetcher);
    const first = await getAccessAuditPage('all');
    await getAccessAuditPage('all', undefined, first.page);
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
      '/api/v1/system/access-audit?action=all&limit=20',
      '/api/v1/system/access-audit?action=all&limit=20&cursor=closed_access_all_20',
    ]);
    expect(
      fetcher.mock.calls.every(([, init]) => init.method === 'GET' && init.cache === 'no-store'),
    ).toBe(true);
  });
  it.each([
    [401, 'WITHDRAWN'],
    [403, 'WITHDRAWN'],
    [404, 'WITHDRAWN'],
    [400, 'CONTEXT_CHANGED'],
    [409, 'CONTEXT_CHANGED'],
    [422, 'CONTEXT_CHANGED'],
    [503, 'UNAVAILABLE'],
  ] as const)('maps%s to%s without reading private error text', async (status, code) => {
    const response = new Response('PRIVATE', { status }),
      text = vi.spyOn(response, 'text');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    await expect(getAccessAuditPage('all')).rejects.toMatchObject({ code });
    expect(text).not.toHaveBeenCalled();
  });
  it.each(['content-type', 'cache-control', 'x-content-type-options'])(
    'rejects missing%s',
    async (header) => {
      const response = accessResponse();
      response.headers.delete(header);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(getAccessAuditPage('all')).rejects.toThrow('INVALID_RESPONSE');
    },
  );
  it.each(['duplicate', 'nested duplicate', 'fractional', 'oversized'])(
    'rejects raw%s',
    async (name) => {
      let raw = JSON.stringify(accessPage(1));
      if (name === 'duplicate')
        raw = raw.replace('"member_count":1', '"member_count":1,"member_count":1');
      if (name === 'nested duplicate')
        raw = raw.replace(
          '"source_kind":"server_access_decision"',
          '"source_kind":"server_access_decision","source_kind":"server_access_decision"',
        );
      if (name === 'fractional') raw = raw.replace('"member_count":1', '"member_count":1.0');
      if (name === 'oversized') raw = ' '.repeat(131073) + raw;
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(new Response(raw, { headers: accessResponse().headers })),
      );
      await expect(getAccessAuditPage('all')).rejects.toThrow('INVALID_RESPONSE');
    },
  );
  it('withdraws a protected response body finishing after logout and never accepts cancelled late reads', async () => {
    configureApiAccess(true);
    const lease = admitApiAccess('a'.repeat(64), performance.now() + 60000, vi.fn());
    const response = accessResponse();
    let finish!: (value: string) => void;
    vi.spyOn(response, 'text').mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    const request = getAccessAuditPage('all');
    await vi.waitFor(() => expect(response.text).toHaveBeenCalled());
    retireApiAccess(lease);
    finish(JSON.stringify(accessPage()));
    await expect(request).rejects.toMatchObject({ code: 'WITHDRAWN' });
    configureApiAccess(false);
    const pending = pendingAccessResponse(),
      abort = new AbortController();
    vi.stubGlobal('fetch', vi.fn().mockReturnValue(pending.promise));
    const old = getAccessAuditPage('all', abort.signal);
    abort.abort();
    pending.resolve(accessResponse());
    await expect(old).rejects.toMatchObject({ name: 'AbortError' });
  });
});
