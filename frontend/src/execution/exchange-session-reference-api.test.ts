import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Instrument } from '../market/api';
import { jsonResponse } from '../market/api.test-support';
import {
  exchangeSessionReferenceError,
  getExchangeSessionReference,
  parseExchangeSessionReference,
  supportsExchangeSessionReference,
  type ExchangeSessionReference,
} from './exchange-session-reference-api';
import {
  exchangeSessionReferenceFixture,
  SESSION_REFERENCE_ETF,
  SESSION_REFERENCE_STOCK,
} from './exchange-session-reference.test-support';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
const reject = (change: (value: ExchangeSessionReference) => void) => {
  const value = exchangeSessionReferenceFixture();
  change(value);
  expect(() => parseExchangeSessionReference(value, SESSION_REFERENCE_ETF)).toThrow(
    'EXCHANGE_SESSION_REFERENCE_INVALID',
  );
};

describe('exchange-session-reference/v1 closed contract', () => {
  it.each([SESSION_REFERENCE_ETF, SESSION_REFERENCE_STOCK])(
    'accepts only the exact supported identity $id and separate historical clocks',
    (instrument) => {
      const value = exchangeSessionReferenceFixture(instrument);
      expect(parseExchangeSessionReference(value, instrument)).toEqual(value);
      value.reference = null;
      expect(parseExchangeSessionReference(value, instrument).reference).toBeNull();
    },
  );

  it.each([
    ['id', 'TEST:XSHG:510300'],
    ['id', 'XSHG:510500'],
    ['symbol', '600519'],
    ['venue', 'XSHE'],
    ['currency', 'USD'],
    ['timezone', 'UTC'],
    ['asset_type', 'stock'],
    ['verification_status', 'fixture'],
  ])('rejects unsupported instrument %s=%s before any fetch', async (field, next) => {
    const instrument = { ...SESSION_REFERENCE_ETF, [field]: next } as Instrument;
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    expect(supportsExchangeSessionReference(instrument)).toBe(false);
    expect(() =>
      parseExchangeSessionReference(exchangeSessionReferenceFixture(), instrument),
    ).toThrow();
    await expect(getExchangeSessionReference(instrument)).rejects.toThrow(
      'EXCHANGE_SESSION_REFERENCE_INVALID',
    );
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each(['contract', 'instrument_id', 'venue', 'timezone', 'checked_at', 'reference'])(
    'requires top field %s',
    (field) => reject((value) => Reflect.deleteProperty(value, field)),
  );
  it.each([
    ['contract', 'exchange-session-reference/v2'],
    ['instrument_id', 'XSHG:600519'],
    ['venue', 'XTEST'],
    ['timezone', 'UTC'],
    ['extra', 'not-admitted'],
    ['checked_at', '2026-02-30T12:00:05Z'],
    ['checked_at', '2026-10-24T20:00:05+08:00'],
    ['checked_at', '0000-10-24T12:00:05Z'],
    ['checked_at', '2026-10-24T12:00:05.0000001Z'],
  ])('rejects changed top field %s=%s', (field, next) => {
    reject((value) => Object.assign(value, { [field]: next }));
  });
  it.each([
    'evidence_id',
    'recorded_at',
    'received_at',
    'effective_from',
    'calendar_year',
    'scheduled_days',
    'first_scheduled_day',
    'last_scheduled_day',
    'exception_coverage',
    'simulation_enabled',
    'segments',
    'sources',
  ])('requires reference field %s', (field) => {
    reject((value) => Reflect.deleteProperty(value.reference!, field));
  });
  it.each([
    ['evidence_id', 'A'.repeat(64)],
    ['evidence_id', 'a'.repeat(63)],
    ['effective_from', '2023-02-17'],
    ['calendar_year', 2027],
    ['scheduled_days', 243],
    ['scheduled_days', '242'],
    ['first_scheduled_day', '2026-01-01'],
    ['last_scheduled_day', '2026-12-30'],
    ['exception_coverage', 'verified'],
    ['simulation_enabled', true],
    ['extra', 'not-admitted'],
    ['recorded_at', '2026-10-24T12:00:05.000002Z'],
    ['recorded_at', '2026-10-24T12:00:03.000000Z'],
    ['recorded_at', '2026-10-24T12:00:04.0000001Z'],
    ['received_at', '2026-10-24T12:00:04.000002Z'],
    ['received_at', '2026-10-24T12:00:03.0000001Z'],
    ['received_at', '2026-10-24T12:00:02Z'],
  ])('rejects changed reference field %s=%s', (field, next) => {
    reject((value) => Object.assign(value.reference!, { [field]: next }));
  });

  it('retains exact sub-millisecond UTC ordering and accepts equivalent UTC suffixes', () => {
    const value = exchangeSessionReferenceFixture();
    value.reference!.recorded_at = value.reference!.received_at;
    value.checked_at = value.reference!.received_at.replace('Z', '+00:00');
    expect(parseExchangeSessionReference(value, SESSION_REFERENCE_ETF)).toEqual(value);
    value.reference!.sources[3].received_at = '2026-10-24T12:00:03.000002Z';
    expect(() => parseExchangeSessionReference(value, SESSION_REFERENCE_ETF)).toThrow();
  });

  it.each([0, 1, 2, 3])('binds all segment fields and original order at index %s', (index) => {
    for (const field of ['kind', 'start', 'end']) {
      reject((value) => Object.assign(value.reference!.segments[index], { [field]: 'wrong' }));
      reject((value) => Reflect.deleteProperty(value.reference!.segments[index], field));
    }
    reject((value) => Object.assign(value.reference!.segments[index], { extra: true }));
    reject((value) => value.reference!.segments.splice(index, 1));
  });

  it.each([0, 1, 2, 3])('binds original source and exact receipt fields at index %s', (index) => {
    for (const field of ['kind', 'url', 'sha256', 'byte_length', 'received_at', 'published_on'])
      reject((value) => Reflect.deleteProperty(value.reference!.sources[index], field));
    const changes: [string, unknown][] = [
      ['kind', 'other'],
      ['url', 'https://evil.example/'],
      ['sha256', 'b'.repeat(64)],
      ['byte_length', 0],
      ['byte_length', '33615'],
      ['published_on', '2026-04-25'],
      ['received_at', '2026-04-23T12:00:00Z'],
      ['received_at', '2026-10-24T12:00:04Z'],
      ['received_at', '2026-10-24T12:00:00.0000001Z'],
      ['extra', true],
    ];
    for (const [field, next] of changes)
      reject((value) => Object.assign(value.reference!.sources[index], { [field]: next }));
    reject((value) => value.reference!.sources.splice(index, 1));
  });

  it('rejects reordered, duplicated and reversed-clock sources', () => {
    reject((value) => value.reference!.sources.reverse());
    reject((value) => {
      value.reference!.sources[1] = value.reference!.sources[0];
    });
    reject((value) => {
      value.reference!.sources[0].received_at = '2026-10-24T12:00:02Z';
    });
    reject((value) => {
      value.reference!.sources.push(value.reference!.sources[0]);
    });
    reject((value) => {
      value.reference!.segments.push(value.reference!.segments[0]);
    });
  });
  it.each([undefined, null, false, 242, [], 'secret-upstream'])(
    'rejects non-object DTO %s',
    (value) => {
      expect(() => parseExchangeSessionReference(value, SESSION_REFERENCE_ETF)).toThrow();
    },
  );
});

describe('independent reference GET transport', () => {
  it('passes a private abort signal and reads only the selected instrument without cache', async () => {
    const fetch = vi.fn().mockResolvedValue(jsonResponse(exchangeSessionReferenceFixture()));
    vi.stubGlobal('fetch', fetch);
    const controller = new AbortController();
    await expect(
      getExchangeSessionReference(SESSION_REFERENCE_ETF, controller.signal),
    ).resolves.toEqual(exchangeSessionReferenceFixture());
    expect(fetch).toHaveBeenCalledExactlyOnceWith(
      '/api/v1/simulations/session-reference?instrument_id=XSHG%3A510300',
      { signal: controller.signal, cache: 'no-store', headers: { Accept: 'application/json' } },
    );
  });
  it.each([403, 404])('withdraws on HTTP %s without decoding the raw body', async (status) => {
    const json = vi.fn().mockRejectedValue(new Error('secret-upstream'));
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status, json }));
    await expect(getExchangeSessionReference(SESSION_REFERENCE_ETF)).rejects.toThrow(
      'EXCHANGE_SESSION_REFERENCE_WITHDRAWN',
    );
    expect(json).not.toHaveBeenCalled();
  });
  it.each([400, 401, 409, 422, 500, 503])('keeps HTTP %s local and unconfirmed', async (status) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status }));
    await expect(getExchangeSessionReference(SESSION_REFERENCE_ETF)).rejects.toThrow(
      'EXCHANGE_SESSION_REFERENCE_UNAVAILABLE',
    );
  });
  it('wraps JSON and network failures without rendering exception text', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('secret-upstream')));
    await expect(getExchangeSessionReference(SESSION_REFERENCE_ETF)).rejects.toThrow(
      'EXCHANGE_SESSION_REFERENCE_UNAVAILABLE',
    );
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: () => {
          throw new Error('secret');
        },
      }),
    );
    await expect(getExchangeSessionReference(SESSION_REFERENCE_ETF)).rejects.toThrow(
      'EXCHANGE_SESSION_REFERENCE_INVALID',
    );
    expect(exchangeSessionReferenceError(new Error('secret'))).not.toContain('secret');
  });
  it('preserves the original aborted transport failure', async () => {
    const controller = new AbortController();
    controller.abort();
    const original = new Error('original cancellation');
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(original));
    await expect(
      getExchangeSessionReference(SESSION_REFERENCE_ETF, controller.signal),
    ).rejects.toBe(original);
  });
});
