import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getStockCashEvidence,
  parseStockCashEvidence,
  stockCashEvidenceTicks,
  verifyStockCashEvidenceSnapshot,
  STOCK_CASH_EVIDENCE_ID,
  StockCashEvidenceApiError,
} from './stock-cash-evidence-api';
import {
  installStockCashCrypto,
  sealStockCashFixture,
  stockCashEvidenceEmpty,
  stockCashEvidenceFixture,
  stockCashResponse,
} from './stock-cash-evidence.test-support';
import pythonFixture from './stock-cash-evidence.test-support.json';

beforeEach(installStockCashCrypto);
afterEach(() => vi.unstubAllGlobals());
const parse = (value: unknown) => parseStockCashEvidence(value, STOCK_CASH_EVIDENCE_ID);
const set = (value: unknown, path: string, replacement: unknown) => {
  const keys = path.split('.');
  let row = value as Record<string, unknown>;
  for (const key of keys.slice(0, -1)) row = row[key] as Record<string, unknown>;
  row[keys.at(-1)!] = replacement;
};

describe('independent stock cash evidence public admission', () => {
  it('admits the ordinary Python synthetic assemble/read DTO and independently verifies its semantic SHA', async () => {
    const parsed = parse(pythonFixture);
    expect(parsed.state).toBe('stored');
    expect(parsed.snapshot_id).toBe(
      '4319ae78cd22e4263a31b5cc68174595c37d6959010a3c71396069c6e70e59f2',
    );
    await expect(verifyStockCashEvidenceSnapshot(parsed)).resolves.toBeUndefined();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => stockCashResponse(pythonFixture)),
    );
    expect(await getStockCashEvidence(STOCK_CASH_EVIDENCE_ID)).toEqual(pythonFixture);
  });
  it('admits complete display-only models without upgrading notice status or inventing report publication', async () => {
    const value = stockCashEvidenceFixture();
    expect(parse(value)).toEqual(value);
    await expect(verifyStockCashEvidenceSnapshot(value)).resolves.toBeUndefined();
    expect(value.evidence.interim_notice.implementation_status).toBe('unverified');
    expect(value.evidence.confirmation.document_published_on).toBeNull();
    expect(value.evidence.yield_ttm).toBeNull();
  });
  it('admits an honestly empty independent source', () =>
    expect(parse(stockCashEvidenceEmpty())).toEqual(stockCashEvidenceEmpty()));
  it('preserves distinct original and adjusted totals and all seven source-clock digits', () => {
    const v = stockCashEvidenceFixture();
    expect(v.evidence.revision.original_intended_total_cash).not.toBe(
      v.evidence.revision.adjusted_rounded_total_cash,
    );
    expect(parse(v)).toEqual(v);
    expect(
      stockCashEvidenceTicks('2026-10-24T01:00:04.1234568Z')! -
        stockCashEvidenceTicks('2026-10-24T01:00:04.1234567+00:00')!,
    ).toBe(1n);
  });
  it.each([
    ['interim_notice', 'annual_notice'],
    ['annual_notice', 'revision'],
    ['revision', 'confirmation'],
  ] as const)(
    'rejects a source receipt order inversion by one 100ns tick: %s before %s',
    (before, after) => {
      const v = stockCashEvidenceFixture();
      v.evidence[after].received_at = v.evidence[before].received_at.replace(
        '.1234567Z',
        '.1234566Z',
      );
      expect(() => parse(v)).toThrowError('STOCK_CASH_EVIDENCE_INVALID_RESPONSE');
    },
  );
  it.each([
    ['interim_notice', 'annual_notice'],
    ['annual_notice', 'revision'],
    ['revision', 'confirmation'],
  ] as const)(
    'admits equal source receipt instants across UTC spellings: %s and %s',
    (before, after) => {
      const v = stockCashEvidenceFixture();
      v.evidence[after].received_at = v.evidence[before].received_at.replace('Z', '+00:00');
      expect(parse(v)).toEqual(v);
    },
  );
  it('admits aggregate source document bytes exactly at four MiB', async () => {
    const v = stockCashEvidenceFixture();
    for (const fact of [
      v.evidence.interim_notice,
      v.evidence.annual_notice,
      v.evidence.revision,
      v.evidence.confirmation,
    ])
      fact.document_size = 1024 * 1024;
    sealStockCashFixture(v);
    expect(parse(v)).toEqual(v);
    await expect(verifyStockCashEvidenceSnapshot(v)).resolves.toBeUndefined();
  });
  it('rejects aggregate source document bytes one above four MiB even when each individual size is legal', () => {
    const v = stockCashEvidenceFixture();
    for (const fact of [
      v.evidence.interim_notice,
      v.evidence.annual_notice,
      v.evidence.revision,
      v.evidence.confirmation,
    ])
      fact.document_size = 1024 * 1024;
    v.evidence.confirmation.document_size += 1;
    sealStockCashFixture(v);
    expect(() => parse(v)).toThrowError('STOCK_CASH_EVIDENCE_INVALID_RESPONSE');
  });
  it.each([
    ['extra', true],
    ['scope', 'fixture'],
    ['instrument_id', 'XSHG:510300'],
    ['contract', 'wrong'],
    ['state', 'ready'],
    ['snapshot_id', 'A'.repeat(64)],
    ['receipt_id', 'x'],
    ['receipt_ordinal', 0],
    ['receipt_ordinal', true],
    ['receipt_ordinal', '1'],
    ['receipt_ordinal', 9007199254740992],
    ['checked_at', '2026-10-24T01:00:04Z'],
    ['recorded_at', '2026-10-24T01:00:04.1234566Z'],
    ['started_at', '2026-10-24T01:00:01.1234568Z'],
    ['completed_at', '2026-10-24T01:00:04.1234566Z'],
    ['started_at', '2026-10-24T00:59:00Z'],
    ['recorded_at', '2026-10-24T01:05:05Z'],
    ['checked_at', '2026-10-24T09:00:06+08:00'],
    ['evidence.extra', true],
    ['evidence.purpose', 'simulation'],
    ['evidence.economic_coverage', 'complete'],
    ['evidence.yield_ttm', '2.9'],
    ['evidence.interim_notice.implementation_status', 'implemented'],
    ['evidence.interim_notice.payment_status', 'paid'],
    ['evidence.annual_notice.differential_distribution', true],
    ['evidence.annual_notice.gross_cash_per_ex_date_share', '28.02424'],
    ['evidence.interim_notice.gross_cash_per_ex_date_share', '23.958'],
    ['evidence.interim_notice.scheduled_ex_date', '2025-12-20'],
    ['evidence.interim_notice.scheduled_record_date', '2025-12-19'],
    ['evidence.annual_notice.document_url', 'https://example.test/document.pdf'],
    ['evidence.annual_notice.document_sha256', 'A'.repeat(64)],
    ['evidence.annual_notice.document_size', 2097153],
    ['evidence.annual_notice.notice_id', '临2025-053'],
    ['evidence.revision.original_intended_total_cash', '35032568759.74'],
    ['evidence.revision.adjusted_rounded_total_cash', '35032568759.73'],
    ['evidence.revision.adjusted_cash_per_share', '28.02424'],
    ['evidence.revision.original_eligible_shares', 1251476040],
    ['evidence.revision.adjusted_excluded_shares', 1],
    ['evidence.revision.cancelled_shares', 0],
    ['evidence.revision.original_total_shares', 1000000000000001],
    ['evidence.revision.cancellation_on', '2026-06-04'],
    ['evidence.confirmation.reported_cash_per_10_shares', '23.957'],
    ['evidence.confirmation.implementation_precision', 'instant'],
    ['evidence.confirmation.implemented_on', '2025-12-20'],
    ['evidence.confirmation.document_published_on', '2026-04-17'],
    ['evidence.confirmation.document_size', 4194305],
    ['evidence.confirmation.payment_status', 'paid'],
    ['evidence.confirmation.received_at', '2026-10-24T01:00:04.1234568Z'],
    ['evidence.confirmation.extra', true],
  ])('rejects %s=%s without exposing arbitrary contents', (path, replacement) => {
    const v = stockCashEvidenceFixture();
    set(v, path, replacement);
    expect(() => parse(v)).toThrowError('STOCK_CASH_EVIDENCE_INVALID_RESPONSE');
  });
  it.each([
    'snapshot_id',
    'receipt_id',
    'receipt_ordinal',
    'recorded_at',
    'started_at',
    'completed_at',
    'evidence',
  ])('empty must keep %s null', (key) => {
    const v = stockCashEvidenceEmpty();
    set(v, key, key === 'receipt_ordinal' ? 1 : 'secret');
    expect(() => parse(v)).toThrowError('STOCK_CASH_EVIDENCE_INVALID_RESPONSE');
  });
  it.each([
    '',
    '2026-02-30T01:00:00Z',
    '2026-10-24T24:00:00Z',
    '2026-10-24T01:60:00Z',
    '2026-10-24T01:00:00.12345678Z',
    '2026-10-24T01:00:00-00:00',
    '2026-10-24T01:00:00',
  ])('rejects malformed UTC clock %s', (value) => expect(stockCashEvidenceTicks(value)).toBeNull());
  it('allows the maximum safe ordinal and rejects missing nested fields', () => {
    const v = stockCashEvidenceFixture();
    v.receipt_ordinal = Number.MAX_SAFE_INTEGER;
    expect(parse(v)).toEqual(v);
    delete (v.evidence.confirmation as unknown as Record<string, unknown>).document_published_on;
    expect(() => parse(v)).toThrow(StockCashEvidenceApiError);
  });
  it('rejects same-shaped but changed semantic identity, including source byte metadata', async () => {
    const v = stockCashEvidenceFixture();
    v.evidence.confirmation.document_sha256 = 'e'.repeat(64);
    expect(parse(v)).toEqual(v);
    await expect(verifyStockCashEvidenceSnapshot(v)).rejects.toThrow(
      'STOCK_CASH_EVIDENCE_INVALID_RESPONSE',
    );
    sealStockCashFixture(v);
    await expect(verifyStockCashEvidenceSnapshot(v)).resolves.toBeUndefined();
  });
});

describe('stock cash evidence GET only transport', () => {
  it('uses exactly the independent no-query GET, no-store and semantic digest verification', async () => {
    const value = stockCashEvidenceFixture();
    const fetcher = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
      async () => stockCashResponse(value),
    );
    vi.stubGlobal('fetch', fetcher);
    const controller = new AbortController();
    expect(await getStockCashEvidence(STOCK_CASH_EVIDENCE_ID, controller.signal)).toEqual(value);
    expect(fetcher).toHaveBeenCalledOnce();
    expect(decodeURIComponent(String(fetcher.mock.calls[0][0]))).toBe(
      '/api/v1/instruments/XSHG:600519/stock-cash-evidence',
    );
    expect(fetcher.mock.calls[0][1]).toMatchObject({
      method: 'GET',
      cache: 'no-store',
      signal: controller.signal,
    });
  });
  it('rejects wrong requested identity before network IO', async () => {
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(getStockCashEvidence('TEST:600519')).rejects.toMatchObject({
      code: 'INVALID_OPTIONS',
      status: 422,
    });
    expect(fetcher).not.toHaveBeenCalled();
  });
  it('fails closed on unavailable WebCrypto and malformed or tampered bodies', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => stockCashResponse()),
    );
    vi.stubGlobal('crypto', {});
    await expect(getStockCashEvidence(STOCK_CASH_EVIDENCE_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    installStockCashCrypto();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('not json')),
    );
    await expect(getStockCashEvidence(STOCK_CASH_EVIDENCE_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it.each([403, 404, 503])(
    'keeps status %s closed and never consumes its arbitrary body',
    async (status) => {
      const response = stockCashResponse('SECRET', status);
      const body = vi.spyOn(response, 'json');
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => response),
      );
      await expect(getStockCashEvidence(STOCK_CASH_EVIDENCE_ID)).rejects.toMatchObject({
        code: 'UNAVAILABLE',
        status,
      });
      expect(body).not.toHaveBeenCalled();
    },
  );
  it('aborted late 403 remains cancellation, never a family-withdrawal signal', async () => {
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return stockCashResponse({}, 403);
      }),
    );
    await expect(
      getStockCashEvidence(STOCK_CASH_EVIDENCE_ID, controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
  });
});
