import { apiFetch } from '../platform/api-fetch';
import type { Section } from './api';

export const FUND_PROFILE_ID = 'XSHG:510300';
export const FUND_PROFILE_REASON =
  '官方中期报告的期末基金资料；金额和年费率仅对应所列报告期，不代表当前规模、现行费率或完整持有成本。';
export type FundProfileBatch = {
  contract: 'fund-profile/v1';
  instrument_id: typeof FUND_PROFILE_ID;
  data_mode: 'real';
  source_id: 'sse-fund-report/v1';
  parser_version: 'sse-510300-interim-profile/v1';
  report: {
    title: string;
    period_start: '2026-01-01';
    period_end: '2026-06-30';
    announced_on: string;
    received_at: string;
    document_url: string;
    document_sha256: string;
    evidence_pages: number[];
    audited: false;
  };
  full_name: string;
  manager: string;
  custodian: string;
  benchmark: string;
  inception_date: string;
  listing_date: string;
  net_assets_cny: string;
  total_units: string;
  unit_nav_cny: string;
  management_fee_annual_rate: string;
  custody_fee_annual_rate: string;
  fee_effective_from: null;
};
export type PublishedFundProfile = {
  instrument_id: typeof FUND_PROFILE_ID;
  data_mode: 'real';
  quality: {
    status: 'partial';
    reason_code: 'FUND_REPORTED_PROFILE';
    reason: typeof FUND_PROFILE_REASON;
  };
  items: [];
  summary: FundProfileBatch & { snapshot_id: string };
  next_cursor: null;
  as_of: '2026-06-30';
};
export type FundProfileResponse = PublishedFundProfile | Section;
export class FundProfileApiError extends Error {
  constructor(
    public readonly code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
    public readonly status: number,
  ) {
    super(code);
  }
}
export const fundProfileKey = (id: string) => ['service', 'fund-profile', id] as const;
function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function exact(value: unknown, keys: readonly string[]): value is Record<string, unknown> {
  return (
    object(value) && Object.keys(value).length === keys.length && keys.every((key) => key in value)
  );
}
function label(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    value.trim() === value &&
    value.length > 0 &&
    value.length <= 160 &&
    [...value].every(
      (character) => character.charCodeAt(0) >= 32 && character.charCodeAt(0) !== 127,
    )
  );
}
function hash(value: unknown): value is string {
  return typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
}
function day(value: unknown): value is string {
  if (typeof value !== 'string' || !/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const stamp = Date.parse(`${value}T00:00:00Z`);
  return Number.isFinite(stamp) && new Date(stamp).toISOString().slice(0, 10) === value;
}
function utc(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    day(value.slice(0, 10)) &&
    /^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?Z$/.test(value)
  );
}
function amount(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    /^(?:0|[1-9]\d{0,17})(?:\.\d{1,8})?$/.test(value) &&
    /[1-9]/.test(value)
  );
}
function rate(value: unknown): value is string {
  if (typeof value !== 'string' || !/^0(?:\.\d{1,8})?$/.test(value)) return false;
  return BigInt((value.split('.')[1] ?? '').padEnd(8, '0')) <= 10_000_000n;
}
function document(value: unknown, announced: string): value is string {
  if (typeof value !== 'string' || value.length > 256) return false;
  const match =
    /^https:\/\/www\.sse\.com\.cn\/disclosure\/fund\/announcement\/c\/(?:new\/)?(\d{4}-\d{2}-\d{2})\/510300_(\d{8})_[A-Za-z0-9_]+\.pdf$/.exec(
      value,
    );
  return Boolean(match && match[1] === announced && match[2] === announced.replaceAll('-', ''));
}
const envelope = [
  'instrument_id',
  'data_mode',
  'quality',
  'items',
  'summary',
  'next_cursor',
  'as_of',
];
const batchKeys = [
  'snapshot_id',
  'contract',
  'instrument_id',
  'data_mode',
  'source_id',
  'parser_version',
  'report',
  'full_name',
  'manager',
  'custodian',
  'benchmark',
  'inception_date',
  'listing_date',
  'net_assets_cny',
  'total_units',
  'unit_nav_cny',
  'management_fee_annual_rate',
  'custody_fee_annual_rate',
  'fee_effective_from',
];
function valid(value: unknown, id: string): value is FundProfileResponse {
  if (
    !exact(value, envelope) ||
    value.instrument_id !== id ||
    !Array.isArray(value.items) ||
    value.items.length !== 0 ||
    value.next_cursor !== null ||
    !exact(value.quality, ['status', 'reason_code', 'reason'])
  )
    return false;
  if (value.data_mode === 'unavailable')
    return (
      value.quality.status === 'not_connected' &&
      label(value.quality.reason_code) &&
      typeof value.quality.reason === 'string' &&
      value.quality.reason.trim().length > 0 &&
      value.quality.reason.length <= 1000 &&
      value.summary === null &&
      value.as_of === null
    );
  if (
    id !== FUND_PROFILE_ID ||
    value.data_mode !== 'real' ||
    value.quality.status !== 'partial' ||
    value.quality.reason_code !== 'FUND_REPORTED_PROFILE' ||
    value.quality.reason !== FUND_PROFILE_REASON ||
    !exact(value.summary, batchKeys)
  )
    return false;
  const batch = value.summary;
  if (
    batch.contract !== 'fund-profile/v1' ||
    batch.instrument_id !== id ||
    batch.data_mode !== 'real' ||
    batch.source_id !== 'sse-fund-report/v1' ||
    batch.parser_version !== 'sse-510300-interim-profile/v1' ||
    !hash(batch.snapshot_id) ||
    !['full_name', 'manager', 'custodian', 'benchmark'].every((key) => label(batch[key])) ||
    !['net_assets_cny', 'total_units', 'unit_nav_cny'].every((key) => amount(batch[key])) ||
    !rate(batch.management_fee_annual_rate) ||
    !rate(batch.custody_fee_annual_rate) ||
    batch.fee_effective_from !== null ||
    !day(batch.inception_date) ||
    !day(batch.listing_date) ||
    batch.inception_date > batch.listing_date ||
    !exact(batch.report, [
      'title',
      'period_start',
      'period_end',
      'announced_on',
      'received_at',
      'document_url',
      'document_sha256',
      'evidence_pages',
      'audited',
    ])
  )
    return false;
  const report = batch.report;
  if (
    !label(report.title) ||
    report.period_start !== '2026-01-01' ||
    report.period_end !== '2026-06-30' ||
    value.as_of !== report.period_end ||
    !day(report.announced_on) ||
    report.period_end > report.announced_on ||
    !utc(report.received_at) ||
    !hash(report.document_sha256) ||
    report.audited !== false ||
    batch.listing_date > report.period_end ||
    !document(report.document_url, report.announced_on) ||
    !Array.isArray(report.evidence_pages) ||
    report.evidence_pages.length < 1 ||
    report.evidence_pages.length > 8 ||
    !report.evidence_pages.every(
      (page, index, pages) =>
        Number.isSafeInteger(page) &&
        page >= 1 &&
        page <= 100 &&
        (index === 0 || page > pages[index - 1]),
    )
  )
    return false;
  // The source's announcement day is a Shanghai date, not a UTC midnight.
  return Date.parse(report.received_at) >= Date.parse(`${report.announced_on}T00:00:00+08:00`);
}
export function parseFundProfile(value: unknown, id: string): FundProfileResponse {
  if (typeof id !== 'string' || id.length > 64 || !/^[A-Z0-9_]+:[A-Z0-9._-]+$/.test(id))
    throw new FundProfileApiError('INVALID_OPTIONS', 422);
  if (!valid(value, id)) throw new FundProfileApiError('INVALID_RESPONSE', 502);
  return value;
}
export async function getFundProfile(
  id: string,
  signal?: AbortSignal,
): Promise<FundProfileResponse> {
  if (typeof id !== 'string' || id.length > 64 || !/^[A-Z0-9_]+:[A-Z0-9._-]+$/.test(id))
    throw new FundProfileApiError('INVALID_OPTIONS', 422);
  signal?.throwIfAborted();
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/instruments/${encodeURIComponent(id)}/profile`, {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal,
    });
    signal?.throwIfAborted();
  } catch (error) {
    signal?.throwIfAborted();
    if (error instanceof FundProfileApiError) throw error;
    throw new FundProfileApiError('UNAVAILABLE', 0);
  }
  if (!response.ok) throw new FundProfileApiError('UNAVAILABLE', response.status);
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    signal?.throwIfAborted();
    throw new FundProfileApiError('INVALID_RESPONSE', 502);
  }
  signal?.throwIfAborted();
  return parseFundProfile(body, id);
}
