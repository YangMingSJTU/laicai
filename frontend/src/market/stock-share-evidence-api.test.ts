import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getStockShareEvidence,
  parseStockShareEvidence,
  stockShareEvidenceTicks,
  STOCK_SHARE_EVIDENCE_ID,
  verifyStockShareEvidenceSnapshot,
} from './stock-share-evidence-api';
import {
  installStockShareCrypto,
  sealStockShareFixture,
  stockShareEvidenceEmpty,
  stockShareEvidenceFixture,
  stockShareResponse,
} from './stock-share-evidence.test-support';

beforeEach(installStockShareCrypto);
afterEach(() => vi.unstubAllGlobals());
const parse = (value: unknown) => parseStockShareEvidence(value, STOCK_SHARE_EVIDENCE_ID);
describe('closed independent stock share evidence read', () => {
  it('accepts stored and uncollected DTOs, hashes UTF8 facts and uses one parameter-free read', async () => {
    const value = stockShareEvidenceFixture();
    expect(parse(value)).toBe(value);
    await verifyStockShareEvidenceSnapshot(value);
    expect(parse(stockShareEvidenceEmpty()).state).toBe('not_collected');
    const fetcher = vi.fn(async () => stockShareResponse(value));
    vi.stubGlobal('fetch', fetcher);
    expect(await getStockShareEvidence(STOCK_SHARE_EVIDENCE_ID)).toEqual(value);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher.mock.calls[0]).toEqual([
      '/api/v1/instruments/XSHG%3A600519/stock-share-evidence',
      expect.objectContaining({
        method: 'GET',
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      }),
    ]);
  });
  it.each([
    (v: ReturnType<typeof stockShareEvidenceFixture>) => Object.assign(v, { scope: 'real' }),
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      delete (v as Partial<typeof v>).source_clock_basis;
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      Object.assign(v.evidence.report, { raw_pdf: 'private' });
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      Object.assign(v.evidence.cancellation, { cancelled_shares: 2188614 });
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.evidence.report.period_end_total_shares = '01250081601';
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.evidence.report.period_end_total_shares = '1250081601.0';
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.evidence.report.main_table_prior_total = '1252270214.00';
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.evidence.report.period_end_total_shares = '1250081602';
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.evidence.cancellation.cancelled_on = '2026-02-30';
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.evidence.report.document_published_on = '2026-08-17' as never;
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.evidence.report.document_url += '?download=1';
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.evidence.cancellation.document_size = 1024 * 1024 + 1;
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.latest_receipt.ordinal = 1.5;
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.latest_receipt.document_received_at.board = '2026-10-26T01:00:02.1234568Z';
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.evidence.report.received_at = '2026-10-26T01:00:02.1234568Z';
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      Object.assign(v.semantic_input.facts.report, { received_at: '2026-10-26T01:00:02Z' });
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.semantic_input.facts.report.period_end_total_shares = '1250081602';
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.latest_receipt.completed_at = '2026-10-26T01:00:51.1234568Z';
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.latest_receipt.recorded_at = '2026-10-26T01:05:03.1234568Z';
    },
    (v: ReturnType<typeof stockShareEvidenceFixture>) => {
      v.checked_at = '2026-10-26T01:00:04.1234566Z';
    },
  ])('rejects malformed or contradictory public values %s', (change) => {
    const value = stockShareEvidenceFixture();
    change(value);
    expect(() => parse(value)).toThrow('STOCK_SHARE_EVIDENCE_INVALID_RESPONSE');
  });
  it('keeps independent first clocks and requires ordered distinct receipts', () => {
    const value = stockShareEvidenceFixture();
    value.latest_receipt = {
      id: 'd'.repeat(64),
      ordinal: 2,
      started_at: '2026-10-26T01:01:00.1234567Z',
      completed_at: '2026-10-26T01:01:03.1234567Z',
      recorded_at: '2026-10-26T01:01:04.1234567Z',
      document_received_at: {
        board: '2026-10-26T01:01:01.1234567Z',
        interim: '2026-10-26T01:01:02.1234567Z',
      },
    };
    value.checked_at = '2026-10-26T01:01:05Z';
    value.evidence.cancellation.received_at = value.latest_receipt.document_received_at.board;
    value.evidence.report.received_at = value.latest_receipt.document_received_at.interim;
    expect(parse(value)).toBe(value);
    value.latest_receipt.ordinal = 1;
    expect(() => parse(value)).toThrow();
  });
  it('rejects a first source clock predating its semantic report period even when latest is valid', () => {
    const value = stockShareEvidenceFixture();
    value.first_receipt = {
      id: 'e'.repeat(64),
      ordinal: 1,
      started_at: '2026-06-01T01:00:00Z',
      completed_at: '2026-06-01T01:00:03Z',
      recorded_at: '2026-06-01T01:00:04Z',
      document_received_at: { board: '2026-06-01T01:00:01Z', interim: '2026-06-01T01:00:02Z' },
    };
    value.latest_receipt.ordinal = 2;
    expect(() => parse(value)).toThrow();
  });
  it('retains exact BigInt integer relationships at the maximum and rejects a forged digest', async () => {
    const value = stockShareEvidenceFixture();
    value.evidence.cancellation.prior_total_shares = value.evidence.report.prior_total_shares =
      '1000000000000000';
    value.evidence.cancellation.cancelled_shares = value.evidence.report.reported_cancelled_shares =
      '1';
    value.evidence.cancellation.result_total_shares =
      value.evidence.report.period_end_total_shares = '999999999999999';
    value.evidence.report.main_table_prior_total = '1000000000000000.00';
    value.evidence.report.main_table_period_end_total = '999999999999999.00';
    sealStockShareFixture(value);
    expect(parse(value)).toBe(value);
    await verifyStockShareEvidenceSnapshot(value);
    value.snapshot_id = 'f'.repeat(64);
    await expect(verifyStockShareEvidenceSnapshot(value)).rejects.toThrow();
  });
  it('does not round away the final 100ns digit or accept malformed UTC dates', () => {
    expect(
      stockShareEvidenceTicks('2026-10-26T01:00:01.1234568Z')! -
        stockShareEvidenceTicks('2026-10-26T01:00:01.1234567Z')!,
    ).toBe(1n);
    for (const value of [
      '2026-02-30T00:00:00Z',
      '2026-10-26T01:00:01.12345678Z',
      '2026-10-26T01:00:01+08:00',
    ])
      expect(stockShareEvidenceTicks(value)).toBeNull();
  });
  it('checks cancellation after receipt and before admitting a late invalid body', async () => {
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return stockShareResponse({ invalid: true });
      }),
    );
    await expect(
      getStockShareEvidence(STOCK_SHARE_EVIDENCE_ID, controller.signal),
    ).rejects.toHaveProperty('name', 'AbortError');
  });
  it('rejects unknown IDs before IO and does not accept partial not_collected envelopes', async () => {
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(getStockShareEvidence('XSHG:600000')).rejects.toThrow('INVALID_OPTIONS');
    expect(fetcher).not.toHaveBeenCalled();
    expect(() => parse({ ...stockShareEvidenceEmpty(), first_receipt: {} })).toThrow();
  });
});
