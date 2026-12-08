import { afterEach, describe, expect, it, vi } from 'vitest';
import { FUND_PROFILE_ID, getFundProfile, parseFundProfile } from './fund-profile-api';
import { fundProfileFixture, unavailableFundProfile } from './fund-profile.test-support';

afterEach(() => vi.unstubAllGlobals());
describe('strict reported fund profile contract', () => {
  it('accepts the exact report and explicit unavailable shape, independently of a quote context', () => {
    const profile = fundProfileFixture(),
      unavailable = unavailableFundProfile();
    expect(parseFundProfile(profile, FUND_PROFILE_ID)).toBe(profile);
    expect(parseFundProfile(unavailable, FUND_PROFILE_ID)).toBe(unavailable);
    const other = unavailableFundProfile('TEST:PROFILE');
    expect(parseFundProfile(other, 'TEST:PROFILE')).toBe(other);
  });
  it.each(['TEST:PROFILE', 'XSHG:510301'])('never gives %s the real 510300 report', (id) => {
    const profile = fundProfileFixture();
    Object.assign(profile, { instrument_id: id });
    Object.assign(profile.summary, { instrument_id: id });
    expect(() => parseFundProfile(profile, id)).toThrow('INVALID_RESPONSE');
  });
  it.each(['envelope', 'quality', 'summary', 'report'] as const)(
    'rejects private extra fields in %s',
    (where) => {
      const profile = fundProfileFixture();
      Object.assign(
        {
          envelope: profile,
          quality: profile.quality,
          summary: profile.summary,
          report: profile.summary.report,
        }[where],
        { private_url: 'PRIVATE' },
      );
      expect(() => parseFundProfile(profile, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
    },
  );
  it.each(['contract', 'source_id', 'parser_version', 'snapshot_id', 'instrument_id'] as const)(
    'rejects wrong source identity %s',
    (key) => {
      const profile = fundProfileFixture();
      Object.assign(profile.summary, { [key]: 'untrusted' });
      expect(() => parseFundProfile(profile, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
    },
  );
  it.each(['status', 'reason_code', 'reason'] as const)(
    'rejects wrong reported quality %s',
    (key) => {
      const profile = fundProfileFixture();
      Object.assign(profile.quality, { [key]: 'valid' });
      expect(() => parseFundProfile(profile, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
    },
  );
  it.each([
    '0',
    '-1',
    '1e10',
    '01',
    '1000000000000000000',
    '1.123456789',
    ['1'],
    { toString: '1' },
    1,
  ])('rejects invalid reported amount %j', (bad) => {
    for (const field of ['net_assets_cny', 'total_units', 'unit_nav_cny']) {
      const profile = fundProfileFixture();
      Object.assign(profile.summary, { [field]: bad });
      expect(() => parseFundProfile(profile, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
    }
  });
  it.each(['-0.01', '0.10000001', '0.123456789', '1', '1e-3', ['0.0015'], 0.0015])(
    'rejects invalid annual rate %j',
    (bad) => {
      const profile = fundProfileFixture();
      Object.assign(profile.summary, { management_fee_annual_rate: bad });
      expect(() => parseFundProfile(profile, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
    },
  );
  it.each([
    '0000-01-01T00:00:00Z',
    '2026-02-30T00:00:00Z',
    '2026-10-19T08:00:00+08:00',
    '2026-10-19T08:00:00.1234567Z',
    '2026-08-28T15:59:59Z',
  ])('rejects invalid or pre-announcement received time %s', (bad) => {
    const profile = fundProfileFixture();
    profile.summary.report.received_at = bad;
    expect(() => parseFundProfile(profile, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
  });
  it('interprets announcement day in Shanghai, preserving microseconds in the DTO', () => {
    const profile = fundProfileFixture();
    profile.summary.report.received_at = '2026-08-28T16:00:00.000001Z';
    expect(parseFundProfile(profile, FUND_PROFILE_ID)).toBe(profile);
  });
  it.each([
    'report-period',
    'as-of',
    'announced',
    'listing',
    'inception',
    'fee-effective',
    'audit',
    'file-host',
    'file-date',
    'file-symbol',
    'file-hash',
    'pages',
    'label',
  ] as const)('rejects inconsistent report %s', (kind) => {
    const profile = fundProfileFixture(),
      batch = profile.summary,
      report = batch.report;
    if (kind === 'report-period') Object.assign(report, { period_end: '2026-07-01' });
    if (kind === 'as-of') Object.assign(profile, { as_of: '2026-10-19' });
    if (kind === 'announced') report.announced_on = '2026-06-29';
    if (kind === 'listing') batch.listing_date = '2026-07-01';
    if (kind === 'inception') batch.inception_date = '2012-05-29';
    if (kind === 'fee-effective') Object.assign(batch, { fee_effective_from: '2026-01-01' });
    if (kind === 'audit') Object.assign(report, { audited: true });
    if (kind === 'file-host')
      report.document_url = report.document_url.replace('www.sse.com.cn', 'PRIVATE.invalid');
    if (kind === 'file-date')
      report.document_url = report.document_url.replace('20260829', '20260830');
    if (kind === 'file-symbol')
      report.document_url = report.document_url.replace('510300_', '510301_');
    if (kind === 'file-hash') report.document_sha256 = 'not-a-hash';
    if (kind === 'pages') report.evidence_pages = [5, 5];
    if (kind === 'label') batch.manager = ' TEST\nPRIVATE';
    expect(() => parseFundProfile(profile, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
  });
  it('accepts zero annual rates but never a fabricated zero net asset amount', () => {
    const profile = fundProfileFixture();
    profile.summary.management_fee_annual_rate = profile.summary.custody_fee_annual_rate = '0';
    expect(parseFundProfile(profile, FUND_PROFILE_ID)).toBe(profile);
  });
  it('requests exactly one GET with no-store and no quote, strategy or account context', async () => {
    const fetch = vi.fn(async () => new Response(JSON.stringify(fundProfileFixture())));
    vi.stubGlobal('fetch', fetch);
    await expect(getFundProfile(FUND_PROFILE_ID)).resolves.toMatchObject({ data_mode: 'real' });
    expect(fetch).toHaveBeenCalledExactlyOnceWith(
      '/api/v1/instruments/XSHG%3A510300/profile',
      expect.objectContaining({
        method: 'GET',
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      }),
    );
  });
  it.each([403, 404, 503])(
    'keeps HTTP %s without parsing or echoing private HTML',
    async (status) => {
      const response = new Response('<html>PRIVATE</html>', { status });
      const json = vi.spyOn(response, 'json');
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => response),
      );
      await expect(getFundProfile(FUND_PROFILE_ID)).rejects.toMatchObject({
        code: 'UNAVAILABLE',
        status,
      });
      expect(json).not.toHaveBeenCalled();
    },
  );
  it('rejects malformed JSON and cancelled late successful decoding', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('PRIVATE')),
    );
    await expect(getFundProfile(FUND_PROFILE_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    const abort = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        abort.abort();
        return new Response(JSON.stringify(fundProfileFixture()));
      }),
    );
    await expect(getFundProfile(FUND_PROFILE_ID, abort.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
  it('rejects invalid identity before fetch and normalizes network errors', async () => {
    const fetch = vi.fn(async () => {
      throw new TypeError('PRIVATE');
    });
    vi.stubGlobal('fetch', fetch);
    await expect(getFundProfile('https://PRIVATE')).rejects.toMatchObject({
      code: 'INVALID_OPTIONS',
    });
    expect(fetch).not.toHaveBeenCalled();
    await expect(getFundProfile(FUND_PROFILE_ID)).rejects.toMatchObject({
      code: 'UNAVAILABLE',
      status: 0,
    });
  });
});
