import { apiFetch } from '../platform/api-fetch';
import type { Instrument } from '../market/api';

type ExchangeSessionInstrument = Pick<
  Instrument,
  'id' | 'symbol' | 'venue' | 'currency' | 'timezone' | 'asset_type' | 'verification_status'
>;

export const EXCHANGE_SESSION_SOURCES = [
  {
    kind: 'rule_notice',
    url: 'https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml',
    published_on: '2026-04-24',
    sha256: '758840542d49dd5d448a4ff8f42e9210085afef7b5e5c01d2f56adfc4c8151c4',
    byte_length: 33615,
  },
  {
    kind: 'rules',
    url: 'https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/10816482/files/e3a3b98e36894edca77841837936e006.docx',
    published_on: '2026-04-24',
    sha256: 'fc922c433438b2636cb631eab25cca405209712acbb6aaded768c45456ff8888',
    byte_length: 65302,
  },
  {
    kind: 'deferred',
    url: 'https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/10816482/files/c4510656662e48dc9d8d0deb8cc864b3.docx',
    published_on: '2026-04-24',
    sha256: 'f4a0d0976a01e3e95f82460170900993824b70d91183e42d09e13ba10a9958c5',
    byte_length: 16476,
  },
  {
    kind: 'holidays',
    url: 'https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml',
    published_on: '2025-12-22',
    sha256: '090c75b3fb9bbcbd447fd93607e28cca821603b897a58ef7df84eb05ea4be841',
    byte_length: 28062,
  },
] as const;
export const EXCHANGE_SESSION_SEGMENTS = [
  { kind: 'opening_auction', start: '09:15', end: '09:25' },
  { kind: 'continuous_am', start: '09:30', end: '11:30' },
  { kind: 'continuous_pm', start: '13:00', end: '14:57' },
  { kind: 'closing_auction', start: '14:57', end: '15:00' },
] as const;
export type ExchangeSessionSource = {
  kind: (typeof EXCHANGE_SESSION_SOURCES)[number]['kind'];
  url: string;
  sha256: string;
  byte_length: number;
  received_at: string;
  published_on: string;
};
export type ExchangeSessionReference = {
  contract: 'exchange-session-reference/v1';
  instrument_id: string;
  venue: 'XSHG';
  timezone: 'Asia/Shanghai';
  checked_at: string;
  reference: {
    evidence_id: string;
    recorded_at: string;
    received_at: string;
    effective_from: '2026-07-06';
    calendar_year: 2026;
    scheduled_days: 242;
    first_scheduled_day: '2026-01-05';
    last_scheduled_day: '2026-12-31';
    exception_coverage: 'unverified';
    simulation_enabled: false;
    segments: { kind: string; start: string; end: string }[];
    sources: ExchangeSessionSource[];
  } | null;
};

const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const fields = (value: Record<string, unknown>, names: string[]) =>
  Object.keys(value).length === names.length && names.every((name) => name in value);
const hash = (value: unknown): value is string =>
  typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const instant = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value) &&
  !value.startsWith('0000') &&
  Number.isFinite(Date.parse(value)) &&
  new Date(value).toISOString().slice(0, 19) === value.slice(0, 19);
const ordered = (value: string) =>
  `${value.slice(0, 19)}.${(value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0')}`;

export function supportsExchangeSessionReference(instrument: ExchangeSessionInstrument): boolean {
  return (
    instrument.venue === 'XSHG' &&
    instrument.currency === 'CNY' &&
    instrument.timezone === 'Asia/Shanghai' &&
    instrument.verification_status !== 'fixture' &&
    ((instrument.id === 'XSHG:510300' &&
      instrument.symbol === '510300' &&
      instrument.asset_type === 'etf') ||
      (instrument.id === 'XSHG:600519' &&
        instrument.symbol === '600519' &&
        instrument.asset_type === 'stock'))
  );
}

export class ExchangeSessionReferenceError extends Error {
  constructor(
    readonly code:
      | 'EXCHANGE_SESSION_REFERENCE_INVALID'
      | 'EXCHANGE_SESSION_REFERENCE_UNAVAILABLE'
      | 'EXCHANGE_SESSION_REFERENCE_WITHDRAWN',
  ) {
    super(code);
    this.name = 'ExchangeSessionReferenceError';
  }
}

function validReference(value: unknown, checkedAt: string): boolean {
  if (value === null) return true;
  if (
    !object(value) ||
    !fields(value, [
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
    ]) ||
    !hash(value.evidence_id) ||
    !instant(value.recorded_at) ||
    !instant(value.received_at) ||
    ordered(value.recorded_at) > ordered(checkedAt) ||
    ordered(value.received_at) > ordered(checkedAt) ||
    ordered(value.received_at) > ordered(value.recorded_at) ||
    value.effective_from !== '2026-07-06' ||
    value.calendar_year !== 2026 ||
    value.scheduled_days !== 242 ||
    value.first_scheduled_day !== '2026-01-05' ||
    value.last_scheduled_day !== '2026-12-31' ||
    value.exception_coverage !== 'unverified' ||
    value.simulation_enabled !== false ||
    !Array.isArray(value.segments) ||
    value.segments.length !== EXCHANGE_SESSION_SEGMENTS.length ||
    !value.segments.every((segment, index) => {
      const expected = EXCHANGE_SESSION_SEGMENTS[index];
      return (
        object(segment) &&
        fields(segment, ['kind', 'start', 'end']) &&
        segment.kind === expected.kind &&
        segment.start === expected.start &&
        segment.end === expected.end
      );
    }) ||
    !Array.isArray(value.sources) ||
    value.sources.length !== EXCHANGE_SESSION_SOURCES.length ||
    !value.sources.every((source, index) => {
      const expected = EXCHANGE_SESSION_SOURCES[index];
      return (
        object(source) &&
        fields(source, ['kind', 'url', 'sha256', 'byte_length', 'received_at', 'published_on']) &&
        source.kind === expected.kind &&
        source.url === expected.url &&
        source.published_on === expected.published_on &&
        source.sha256 === expected.sha256 &&
        source.byte_length === expected.byte_length &&
        instant(source.received_at) &&
        ordered(source.received_at) <= ordered(value.received_at as string) &&
        source.received_at.slice(0, 10) >= expected.published_on &&
        (index === 0 ||
          ordered((value.sources as ExchangeSessionSource[])[index - 1].received_at) <=
            ordered(source.received_at))
      );
    })
  )
    return false;
  return value.sources.some(
    (source) => ordered(source.received_at as string) === ordered(value.received_at as string),
  );
}

export function parseExchangeSessionReference(
  value: unknown,
  instrument: ExchangeSessionInstrument,
): ExchangeSessionReference {
  if (
    !supportsExchangeSessionReference(instrument) ||
    !object(value) ||
    !fields(value, ['contract', 'instrument_id', 'venue', 'timezone', 'checked_at', 'reference']) ||
    value.contract !== 'exchange-session-reference/v1' ||
    value.instrument_id !== instrument.id ||
    value.venue !== 'XSHG' ||
    value.timezone !== 'Asia/Shanghai' ||
    !instant(value.checked_at) ||
    !validReference(value.reference, value.checked_at)
  )
    throw new ExchangeSessionReferenceError('EXCHANGE_SESSION_REFERENCE_INVALID');
  return value as ExchangeSessionReference;
}

export async function getExchangeSessionReference(
  instrument: ExchangeSessionInstrument,
  signal?: AbortSignal,
): Promise<ExchangeSessionReference> {
  if (!supportsExchangeSessionReference(instrument))
    throw new ExchangeSessionReferenceError('EXCHANGE_SESSION_REFERENCE_INVALID');
  let response: Response;
  try {
    response = await apiFetch(
      `/api/v1/simulations/session-reference?${new URLSearchParams({ instrument_id: instrument.id })}`,
      { signal, cache: 'no-store', headers: { Accept: 'application/json' } },
    );
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ExchangeSessionReferenceError('EXCHANGE_SESSION_REFERENCE_UNAVAILABLE');
  }
  if (response.status === 403 || response.status === 404)
    throw new ExchangeSessionReferenceError('EXCHANGE_SESSION_REFERENCE_WITHDRAWN');
  if (!response.ok)
    throw new ExchangeSessionReferenceError('EXCHANGE_SESSION_REFERENCE_UNAVAILABLE');
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new ExchangeSessionReferenceError('EXCHANGE_SESSION_REFERENCE_INVALID');
  }
  return parseExchangeSessionReference(value, instrument);
}

export function exchangeSessionReferenceError(error: unknown): string {
  if (error instanceof ExchangeSessionReferenceError) {
    if (error.code === 'EXCHANGE_SESSION_REFERENCE_INVALID')
      return '时段参考未通过身份、来源或格式校验，未显示不可信记录。';
    if (error.code === 'EXCHANGE_SESSION_REFERENCE_WITHDRAWN')
      return '该品种的时段参考当前不可读取，未保留先前内容。';
  }
  return '暂时无法读取时段参考，未显示未经重新确认的旧值。';
}
