import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getSecurityAuditPage,
  parseSecurityAuditPage,
  securityAuditUtc,
  type SecurityAuditPage,
} from './security-audit-api';
import {
  auditId,
  auditPage,
  auditResponse,
  pendingAuditResponse,
} from './security-audit.test-support';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('security audit exact UTC admission', () => {
  it('preserves microseconds, canonicalizes UTC and does not round a 1us ordering boundary', () => {
    expect(securityAuditUtc('2026-10-24T01:00:00.000001Z').canonical).toBe(
      '2026-10-24T01:00:00.000001+00:00',
    );
    expect(securityAuditUtc('2026-10-24T01:00:00.1Z').canonical).toBe(
      '2026-10-24T01:00:00.100000+00:00',
    );
    expect(securityAuditUtc('2026-10-24T01:00:00.000000Z').canonical).toBe(
      '2026-10-24T01:00:00+00:00',
    );
    expect(
      securityAuditUtc('2026-10-24T01:00:00.000002Z').micros -
        securityAuditUtc('2026-10-24T01:00:00.000001Z').micros,
    ).toBe(1n);
    const page = auditPage(1);
    page.items[0].event.occurred_at = '2026-10-24T00:59:59.000003Z';
    expect(() => parseSecurityAuditPage(page)).toThrow('INVALID_RESPONSE');
  });
  it.each([
    '',
    ' 2026-10-24T01:00:00Z',
    '0000-01-01T00:00:00Z',
    '2026-02-29T00:00:00Z',
    '2026-04-31T00:00:00Z',
    '2026-10-24T24:00:00Z',
    '2026-10-24T01:00:60Z',
    '2026-10-24T01:00:00.0000001Z',
    '2026-10-24T01:00:00+08:00',
    '2026-10-24T01:00:00-00:00',
    123,
    null,
  ])('rejects invalid/nonUTC %s', (value) => {
    expect(() => securityAuditUtc(value)).toThrow('INVALID_RESPONSE');
  });
});

describe('security audit closed pages and fixed chain', () => {
  it('rejects a 1us recording clock regression within an otherwise bound page', () => {
    const page = auditPage();
    page.items[0].event.occurred_at = '2026-10-24T00:59:58+00:00';
    page.items[1].event.occurred_at = '2026-10-24T00:59:58+00:00';
    page.items[0].recorded_at = '2026-10-24T00:59:59.000001+00:00';
    page.items[1].recorded_at = '2026-10-24T00:59:59.000002+00:00';
    expect(() => parseSecurityAuditPage(page)).toThrow('INVALID_RESPONSE');
  });
  it('rejects a 1us recording clock regression across fixed pages', () => {
    const first = parseSecurityAuditPage(auditPage());
    const next = auditPage(23, 3);
    next.items[0].recorded_at = '2026-10-24T00:59:59.000003+00:00';
    expect(() => parseSecurityAuditPage(next, first)).toThrow('INVALID_RESPONSE');
  });
  it('admits a complete 20+3 prefix, empty page, and equivalent UTC serialization', () => {
    const first = parseSecurityAuditPage(auditPage());
    const next = auditPage(23, 3);
    next.snapshot_at = next.snapshot_at.replace('+00:00', 'Z');
    next.checked_at = '2026-10-24T01:00:01.123456Z';
    expect(parseSecurityAuditPage(next, first).items.map((item) => item.ordinal)).toEqual([
      3, 2, 1,
    ]);
    expect(parseSecurityAuditPage(auditPage(0)).items).toEqual([]);
  });
  const invalidCases: [string, (page: SecurityAuditPage) => void][] = [
    ['page extra', (p) => Object.assign(p, { secret: 'private' })],
    ['watermark extra', (p) => Object.assign(p.watermark, { secret: 'private' })],
    ['record extra', (p) => Object.assign(p.items[0], { secret: 'private' })],
    ['event extra', (p) => Object.assign(p.items[0].event, { origin: 'private' })],
    ['missing page field', (p) => Reflect.deleteProperty(p, 'verification')],
    ['missing event field', (p) => Reflect.deleteProperty(p.items[0].event, 'before_version')],
    ['bad contract', (p) => Object.assign(p, { contract: 'incident-page/v1' })],
    ['bad verification', (p) => Object.assign(p, { verification: 'whole_history' })],
    ['unsafe watermark', (p) => (p.watermark.ordinal = Number.MAX_SAFE_INTEGER + 1)],
    ['fraction ordinal', (p) => (p.items[0].ordinal = 23.5)],
    ['head mismatch', (p) => (p.watermark.head_id = auditId(22))],
    ['negative ordinal', (p) => (p.watermark.ordinal = -1)],
    ['head null', (p) => (p.watermark.head_id = null)],
    ['uppercase hash', (p) => (p.items[0].id = 'A'.repeat(64))],
    ['short hash', (p) => (p.items[0].previous_id = 'a')],
    ['wrong sequence', (p) => p.items[1].ordinal--],
    ['broken previous', (p) => (p.items[1].id = auditId(21))],
    [
      'duplicate occurrence',
      (p) => (p.items[1].event.occurrence_id = p.items[0].event.occurrence_id),
    ],
    ['invented actor', (p) => Object.assign(p.items[0].event, { actor: 'administrator' })],
    ['invented reason', (p) => Object.assign(p.items[0].event, { reason: 'private exception' })],
    ['business object', (p) => Object.assign(p.items[0].event, { object_id: 'account-secret' })],
    ['before version', (p) => Object.assign(p.items[0].event, { before_version: 3 })],
    ['after version', (p) => Object.assign(p.items[0].event, { after_version: 4 })],
    ['wrong action', (p) => Object.assign(p.items[0].event, { action: 'attack_confirmed' })],
    ['wrong object kind', (p) => Object.assign(p.items[0].event, { object_kind: 'account' })],
    ['after snapshot microsecond', (p) => (p.items[0].recorded_at = '2026-10-24T01:00:00.123457Z')],
    ['checked before snapshot', (p) => (p.checked_at = '2026-10-24T01:00:00.123455Z')],
    ['wrong TTL microsecond', (p) => (p.expires_at = '2026-10-24T01:15:00.123457Z')],
    ['expired checked', (p) => (p.checked_at = p.expires_at)],
    ['truncated middle page', (p) => p.items.pop()],
    ['too many items', (p) => p.items.push(p.items[0])],
    ['cursor whitespace', (p) => (p.next_cursor = ' opaque')],
    ['cursor padding', (p) => (p.next_cursor = 'opaque=')],
    ['cursor excessive', (p) => (p.next_cursor = 'a'.repeat(2049))],
    ['cursor missing', (p) => (p.next_cursor = null)],
    [
      'false end',
      (p) => {
        p.has_more = false;
        p.next_cursor = null;
      },
    ],
  ];
  it.each(invalidCases)('rejects %s', (_, change) => {
    const page = auditPage();
    change(page);
    expect(() => parseSecurityAuditPage(page)).toThrow('INVALID_RESPONSE');
  });
  it.each(['watermark', 'snapshot', 'expiry', 'checked', 'head', 'skip', 'end', 'empty'])(
    'rejects continuation drift %s',
    (change) => {
      const first = parseSecurityAuditPage(auditPage());
      const next = auditPage(23, 3);
      if (change === 'watermark') next.watermark.ordinal++;
      if (change === 'snapshot') {
        next.snapshot_at = '2026-10-24T01:00:00.123455Z';
        next.expires_at = '2026-10-24T01:15:00.123455Z';
      }
      if (change === 'expiry') next.expires_at = '2026-10-24T01:15:00.123457Z';
      if (change === 'checked') next.checked_at = '2026-10-24T01:00:00.123455Z';
      if (change === 'head') next.items[0].id = auditId(99);
      if (change === 'skip') next.items.shift();
      if (change === 'end') next.items[2].previous_id = auditId(99);
      if (change === 'empty') next.items = [];
      expect(() => parseSecurityAuditPage(next, first)).toThrow('INVALID_RESPONSE');
    },
  );
  it('accepts all three closed reasons but no coercible object reason', () => {
    for (const reason of [
      'WRITE_HOST_REJECTED',
      'CROSS_SITE_WRITE_REJECTED',
      'WRITE_ORIGIN_REJECTED',
    ] as const) {
      const page = auditPage(1);
      page.items[0].event.reason = reason;
      expect(parseSecurityAuditPage(page).items[0].event.reason).toBe(reason);
    }
    const page = auditPage(1);
    Object.assign(page.items[0].event, { reason: { toString: () => 'WRITE_HOST_REJECTED' } });
    expect(() => parseSecurityAuditPage(page)).toThrow('INVALID_RESPONSE');
  });
});

describe('bounded private audit GET transport', () => {
  it('uses no-store, fixed20, closed opaque continuation and only GET', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(auditResponse())
      .mockResolvedValueOnce(auditResponse(auditPage(23, 3)));
    vi.stubGlobal('fetch', fetcher);
    const first = await getSecurityAuditPage();
    await getSecurityAuditPage(undefined, first.page);
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
      '/api/v1/system/security-audit?limit=20',
      '/api/v1/system/security-audit?limit=20&cursor=opaque_3',
    ]);
    expect(fetcher.mock.calls[0][1]).toMatchObject({
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
    });
  });
  it.each([
    [403, 'FORBIDDEN'],
    [400, 'EXPIRED'],
    [409, 'EXPIRED'],
    [410, 'EXPIRED'],
    [503, 'UNAVAILABLE'],
    [500, 'UNAVAILABLE'],
  ])('maps status%s without reading unsafe body', async (status, code) => {
    const response = new Response('PRIVATE_BODY', { status: Number(status) });
    const text = vi.spyOn(response, 'text');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    await expect(getSecurityAuditPage()).rejects.toMatchObject({ code });
    expect(text).not.toHaveBeenCalled();
  });
  it.each(['content-type', 'no-store', 'redirect', 'oversize', 'json', 'read-error', 'invalid'])(
    'rejects %s successful body',
    async (kind) => {
      let response = auditResponse();
      if (kind === 'content-type') response.headers.set('content-type', 'text/html');
      if (kind === 'no-store') response.headers.delete('cache-control');
      if (kind === 'redirect') Object.defineProperty(response, 'redirected', { value: true });
      if (kind === 'oversize') response = auditResponse({ private: 'a'.repeat(131073) });
      if (kind === 'json') vi.spyOn(response, 'text').mockResolvedValue('{');
      if (kind === 'read-error') vi.spyOn(response, 'text').mockRejectedValue(new Error('PRIVATE'));
      if (kind === 'invalid') response = auditResponse({ private: true });
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(getSecurityAuditPage()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    },
  );
  it('charges body transport time against the original server-derived deadline', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(100);
    const page = auditPage(0);
    page.checked_at = '2026-10-24T01:15:00.123455Z';
    const response = auditResponse(page);
    vi.spyOn(response, 'text').mockImplementation(async () => {
      clock.mockReturnValue(101);
      return JSON.stringify(page);
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    await expect(getSecurityAuditPage()).rejects.toMatchObject({ code: 'EXPIRED' });
  });
  it('keeps aborted late fetches/body reads aborted rather than invalid or successful', async () => {
    const pending = pendingAuditResponse();
    vi.stubGlobal('fetch', vi.fn().mockReturnValue(pending.promise));
    const controller = new AbortController();
    const read = getSecurityAuditPage(controller.signal);
    controller.abort();
    pending.resolve(auditResponse());
    await expect(read).rejects.toMatchObject({ name: 'AbortError' });
  });
});
