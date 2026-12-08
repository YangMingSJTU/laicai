import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '../market/api.test-support';
import { READINESS_INSTRUMENT } from './readiness.test-support';
import {
  getSourceInventory,
  parseSourceInventory,
  SourceInventoryError,
  sourceInventoryError,
  type SourceInventory,
} from './source-inventory-api';
import {
  sourceInventoryFixture,
  withCalendarCollectionReceipt,
} from './source-inventory.test-support';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
const fixture = () => sourceInventoryFixture(READINESS_INSTRUMENT);
function rejects(change: (value: SourceInventory) => void) {
  const value = fixture();
  change(value);
  expect(() => parseSourceInventory(value, READINESS_INSTRUMENT)).toThrow(
    'SOURCE_INVENTORY_INVALID',
  );
}

describe('read-only source inventory contract', () => {
  it('keeps research counts, receipts and explicit unknowns without granting permission', () => {
    const value = parseSourceInventory(fixture(), READINESS_INSTRUMENT);
    expect(value.items[0].record_count).toBe(183);
    expect(value.items[1].record_count).toBe(242);
    expect(value.items[1].received_at).toBeNull();
    expect(value.items[2].record_count).toBeNull();
    expect(value.simulation_enabled).toBe(false);
    expect(value.formal_data_ready).toBe(false);
    const missing = sourceInventoryFixture(READINESS_INSTRUMENT, false);
    expect(parseSourceInventory(missing, READINESS_INSTRUMENT).view_context).toBeNull();
    expect(missing.items.every((item) => item.record_count === null)).toBe(true);
  });

  it('binds identity, venue, currency and timezone exactly', () => {
    for (const field of ['instrument_id', 'venue', 'currency', 'timezone'] as const)
      rejects((value) => {
        value[field] = 'OTHER';
      });
    for (const instrument of [
      { ...READINESS_INSTRUMENT, id: 'TEST:BLOCKED' },
      { ...READINESS_INSTRUMENT, verification_status: 'fixture' as const },
    ]) {
      expect(() => parseSourceInventory(sourceInventoryFixture(instrument), instrument)).toThrow(
        'SOURCE_INVENTORY_INVALID',
      );
    }
  });

  it('rejects permission escalation, unknown top-level fields and changed contracts', () => {
    for (const field of ['simulation_enabled', 'formal_data_ready'] as const)
      rejects((value) => Object.assign(value, { [field]: true }));
    rejects((value) => Object.assign(value, { contract: 'simulation-source-inventory/v1' }));
    rejects((value) => Object.assign(value, { provider_payload: 'private' }));
    rejects((value) => Object.assign(value.items[0], { provider_payload: 'private' }));
  });

  it('requires exactly five unique, known categories', () => {
    rejects((value) => value.items.pop());
    rejects((value) => value.items.push(structuredClone(value.items[0])));
    rejects((value) => {
      value.items[4] = structuredClone(value.items[0]);
    });
    rejects((value) => Object.assign(value.items[4], { category: 'unknown' }));
  });

  it('requires literal string statuses instead of coerced arrays, objects or booleans', () => {
    for (const record_status of [['present'], ['missing'], ['invalid'], {}, true, false, null])
      rejects((value) => Object.assign(value.items[0], { record_status }));
  });

  it('binds market evidence to the view and requires sealed calendar evidence', () => {
    rejects((value) => {
      value.items[0].evidence_id = 'c'.repeat(64);
    });
    rejects((value) => {
      value.items[1].evidence_id = 'calendar-label';
    });
    for (const view_context of [null, 'a'.repeat(64), `v1:${'a'.repeat(64)}:none:0`])
      rejects((value) => Object.assign(value, { view_context }));
    const value = fixture();
    value.view_context = `v1:${'a'.repeat(64)}:${'c'.repeat(64)}:17`;
    expect(parseSourceInventory(value, READINESS_INSTRUMENT)).toEqual(value);
  });

  it('rejects fabricated or malformed counts and incomplete present records', () => {
    for (const record_count of [0, -1, 1.5, '183', Number.MAX_SAFE_INTEGER + 1, null])
      rejects((value) => Object.assign(value.items[0], { record_count }));
    for (const field of ['evidence_id', 'coverage_start', 'coverage_end', 'as_of'] as const)
      rejects((value) => {
        value.items[0][field] = null;
      });
    rejects((value) => {
      value.items[0].source_ids = [];
    });
    rejects((value) => {
      value.items[2].record_count = 0;
    });
    rejects((value) => {
      value.items[2].received_at = value.checked_at;
    });
  });

  it('validates real calendar dates and ordered coverage', () => {
    for (const coverage_start of ['2026-02-30', '2026-13-01', '0000-01-01', '2026-1-01'])
      rejects((value) => Object.assign(value.items[0], { coverage_start }));
    rejects((value) => {
      value.items[0].coverage_start = '2026-09-19';
    });
  });

  it('accepts UTC offsets and microseconds but rejects future or reordered timestamps', () => {
    const value = fixture();
    value.checked_at = '2026-09-19T08:00:00.123456+00:00';
    value.items[0].as_of = value.checked_at;
    value.items[0].received_at = value.checked_at;
    value.items[0].source_published_at = '2026-09-19T08:00:00.123455Z';
    expect(parseSourceInventory(value, READINESS_INSTRUMENT)).toEqual(value);
    for (const checked_at of [
      '2026-02-30T08:00:00Z',
      '2026-09-19T24:00:00Z',
      '2026-09-19T16:00:00+08:00',
      '2026-09-19T08:00:00',
    ])
      rejects((data) => Object.assign(data, { checked_at }));
    for (const field of ['received_at', 'as_of', 'source_published_at'] as const)
      rejects((data) => {
        data.items[0][field] = '2026-09-19T08:00:00.000001Z';
      });
    rejects((data) => {
      data.items[0].source_published_at = '2026-09-18T08:00:00.000001Z';
    });
  });

  it('requires market receipts no later than the sealed cutoff and leaves calendar receipts unknown', () => {
    rejects((value) => {
      value.items[0].received_at = null;
    });
    rejects((value) => {
      value.items[0].received_at = '2026-09-18T08:30:00.000001Z';
    });
    rejects((value) => {
      value.items[1].received_at = value.items[1].as_of;
    });
    const value = fixture();
    value.items[0].as_of = '2026-09-18T08:30:00.123456+00:00';
    value.items[0].received_at = '2026-09-18T08:30:00.123456Z';
    expect(parseSourceInventory(value, READINESS_INSTRUMENT).items[1].received_at).toBeNull();
  });

  it('preserves invalid records as invalid and unknown safe blockers as blockers', () => {
    const value = fixture();
    value.items[0].record_status = 'invalid';
    value.items[0].blockers = ['NEW_SAFE_BLOCKER'];
    expect(parseSourceInventory(value, READINESS_INSTRUMENT).items[0].record_status).toBe(
      'invalid',
    );
    for (const blockers of [[], ['private details'], ['<script>'], ['MISSING', 'MISSING']])
      rejects((data) => Object.assign(data.items[0], { blockers }));
    rejects((data) => {
      data.items[0].source_ids = ['source', 'source'];
    });
  });

  it('admits an exact paired SDK receipt without changing data readiness or the market cutoff', () => {
    const value = withCalendarCollectionReceipt(fixture());
    const calendar = value.items[1];
    expect(calendar.collection_receipt!.registered_at > value.items[0].as_of!).toBe(true);
    expect(parseSourceInventory(value, READINESS_INSTRUMENT)).toEqual(value);
    expect(value.simulation_enabled).toBe(false);
    expect(value.formal_data_ready).toBe(false);
    calendar.collection_receipt!.stdout_bytes = 2 * 1024 * 1024;
    expect(parseSourceInventory(value, READINESS_INSTRUMENT)).toEqual(value);
  });

  it.each([
    ['id', 'not-a-hash'],
    ['calendar_snapshot_id', 'f'.repeat(64)],
    ['request_start', '2026-01-02'],
    ['request_end', '2027-12-31'],
    ['request_started_at', '2026-09-18T07:00:00.000003+00:00'],
    ['received_at', '2026-09-18T07:00:00.000001+00:00'],
    ['registered_at', '2026-09-18T07:00:00.000001+00:00'],
    ['registered_at', '2026-09-19T08:00:00.000001+00:00'],
    ['request_started_at', '2026-09-18T14:59:59.000001+08:00'],
    ['registered_at', '2026-02-30T08:00:00.000001Z'],
    ['stdout_bytes', 0],
    ['stdout_bytes', true],
    ['stdout_bytes', '19142'],
    ['stdout_bytes', 2 * 1024 * 1024 + 1],
    ['stdout_bytes', 1.5],
    ['stdout_sha256', 'F'.repeat(64)],
    ['metadata_sha256', 'provider-data'],
    ['evidence_level', 'raw_http'],
  ])('rejects malformed or mismatched calendar receipt %s=%s', (field, value) => {
    const data = withCalendarCollectionReceipt(fixture());
    Object.assign(data.items[1].collection_receipt!, { [field]: value });
    expect(() => parseSourceInventory(data, READINESS_INSTRUMENT)).toThrow(
      'SOURCE_INVENTORY_INVALID',
    );
  });

  it('requires the exact eleven receipt fields and refuses payload/approval/fallback additions', () => {
    for (const field of ['id', 'registered_at', 'metadata_sha256']) {
      const data = withCalendarCollectionReceipt(fixture());
      delete (data.items[1].collection_receipt as unknown as Record<string, unknown>)[field];
      expect(() => parseSourceInventory(data, READINESS_INSTRUMENT)).toThrow();
    }
    for (const extra of [
      'stdout_base64',
      'database_identity',
      'approved',
      'fallback_to_previous',
    ]) {
      const data = withCalendarCollectionReceipt(fixture());
      Object.assign(data.items[1].collection_receipt!, { [extra]: true });
      expect(() => parseSourceInventory(data, READINESS_INSTRUMENT)).toThrow();
    }
  });

  it('separates missing and invalid receipt outcomes while retaining valid calendar and market records', () => {
    for (const code of [
      'CALENDAR_COLLECTION_RECEIPT_MISSING',
      'CALENDAR_COLLECTION_RECEIPT_INVALID',
    ]) {
      const value = fixture();
      value.items[1].blockers = ['OPEN_TIMES_NOT_CAPTURED', 'SIMULATION_USE_NOT_APPROVED', code];
      const parsed = parseSourceInventory(value, READINESS_INSTRUMENT);
      expect(parsed.items[0].record_count).toBe(183);
      expect(parsed.items[1]).toMatchObject({
        record_status: 'present',
        record_count: 242,
        received_at: null,
        collection_receipt: null,
      });
    }
    for (const blockers of [
      ['OPEN_TIMES_NOT_CAPTURED'],
      ['CALENDAR_COLLECTION_RECEIPT_MISSING', 'CALENDAR_COLLECTION_RECEIPT_INVALID'],
    ])
      rejects((value) => {
        value.items[1].blockers = blockers;
      });
    for (const code of [
      'CALENDAR_COLLECTION_RECEIPT_MISSING',
      'CALENDAR_COLLECTION_RECEIPT_INVALID',
    ]) {
      const data = withCalendarCollectionReceipt(fixture());
      data.items[1].blockers.push(code);
      expect(() => parseSourceInventory(data, READINESS_INSTRUMENT)).toThrow();
    }
  });

  it('never accepts receipt evidence on another category or a missing/invalid calendar', () => {
    for (const index of [0, 2, 3, 4]) {
      const data = withCalendarCollectionReceipt(fixture());
      data.items[index].collection_receipt = data.items[1].collection_receipt;
      expect(() => parseSourceInventory(data, READINESS_INSTRUMENT)).toThrow();
    }
    for (const record_status of ['missing', 'invalid'] as const) {
      const data = withCalendarCollectionReceipt(fixture());
      data.items[1].record_status = record_status;
      expect(() => parseSourceInventory(data, READINESS_INSTRUMENT)).toThrow();
    }
    const data = withCalendarCollectionReceipt(fixture());
    data.items[1].as_of = '2026-09-18T07:00:00.000001+00:00';
    expect(() => parseSourceInventory(data, READINESS_INSTRUMENT)).toThrow();
  });

  it('rejects calendar receipt state codes on another category or an unsealed calendar', () => {
    for (const code of [
      'CALENDAR_COLLECTION_RECEIPT_MISSING',
      'CALENDAR_COLLECTION_RECEIPT_INVALID',
    ]) {
      for (const index of [0, 2, 3, 4]) {
        const data = fixture();
        data.items[index].blockers.push(code);
        expect(() => parseSourceInventory(data, READINESS_INSTRUMENT)).toThrow(
          'SOURCE_INVENTORY_INVALID',
        );
      }
      for (const record_status of ['missing', 'invalid'] as const) {
        const data = sourceInventoryFixture(READINESS_INSTRUMENT, false);
        data.items[1].record_status = record_status;
        data.items[1].blockers = [code];
        expect(() => parseSourceInventory(data, READINESS_INSTRUMENT)).toThrow(
          'SOURCE_INVENTORY_INVALID',
        );
      }
    }
  });

  it('requests only the selected identity with GET, no-store and cancellation', async () => {
    const fetch = vi.fn().mockResolvedValue(jsonResponse(fixture()));
    vi.stubGlobal('fetch', fetch);
    const controller = new AbortController();
    await getSourceInventory(READINESS_INSTRUMENT, controller.signal);
    const [input, init] = fetch.mock.calls[0];
    const url = new URL(String(input), 'http://localhost');
    expect(url.pathname).toBe('/api/v1/simulations/sources');
    expect([...url.searchParams]).toEqual([['instrument_id', READINESS_INSTRUMENT.id]]);
    expect(init).toMatchObject({ signal: controller.signal, cache: 'no-store' });
    expect(init.method ?? 'GET').toBe('GET');
    expect(init.body).toBeUndefined();
  });

  it('sanitizes transport and API failures without parsing provider diagnostics', async () => {
    const fetch = vi.fn().mockRejectedValue(new Error('private-provider-diagnostics'));
    vi.stubGlobal('fetch', fetch);
    await expect(getSourceInventory(READINESS_INSTRUMENT)).rejects.toThrow(
      'SOURCE_INVENTORY_UNAVAILABLE',
    );
    const json = vi.fn().mockResolvedValue({ private: 'provider-raw' });
    fetch.mockResolvedValue({ ok: false, json });
    await expect(getSourceInventory(READINESS_INSTRUMENT)).rejects.toThrow(
      'SOURCE_INVENTORY_UNAVAILABLE',
    );
    expect(json).not.toHaveBeenCalled();
    expect(sourceInventoryError(new Error('private'))).not.toMatch(/private/);
  });

  it('rejects malformed JSON and preserves cancellation instead of converting it to success', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response('{invalid', { status: 200 }));
    vi.stubGlobal('fetch', fetch);
    await expect(getSourceInventory(READINESS_INSTRUMENT)).rejects.toThrow(
      'SOURCE_INVENTORY_INVALID',
    );
    const controller = new AbortController();
    controller.abort();
    const abort = new DOMException('cancelled', 'AbortError');
    fetch.mockRejectedValue(abort);
    await expect(getSourceInventory(READINESS_INSTRUMENT, controller.signal)).rejects.toBe(abort);
    expect(sourceInventoryError(new SourceInventoryError('SOURCE_INVENTORY_INVALID'))).toContain(
      '未显示不可信记录',
    );
  });
});
