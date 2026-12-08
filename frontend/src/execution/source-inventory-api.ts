import { apiFetch } from '../platform/api-fetch';
import type { Instrument } from '../market/api';

export const SOURCE_CATEGORIES = ['market', 'calendar', 'opening', 'actions', 'rules'] as const;
export type SourceCategory = (typeof SOURCE_CATEGORIES)[number];
export type CalendarCollectionReceipt = {
  id: string;
  calendar_snapshot_id: string;
  request_start: string;
  request_end: string;
  request_started_at: string;
  received_at: string;
  registered_at: string;
  stdout_bytes: number;
  stdout_sha256: string;
  metadata_sha256: string;
  evidence_level: 'sdk_decoded_stdout_json';
};
export type SourceInventoryItem = {
  category: SourceCategory;
  record_status: 'present' | 'missing' | 'invalid';
  evidence_id: string | null;
  coverage_start: string | null;
  coverage_end: string | null;
  record_count: number | null;
  received_at: string | null;
  as_of: string | null;
  source_published_at: string | null;
  source_ids: string[];
  blockers: string[];
  collection_receipt: CalendarCollectionReceipt | null;
};
export type SourceInventory = {
  contract: 'simulation-source-inventory/v2';
  instrument_id: string;
  venue: string;
  currency: string;
  timezone: string;
  checked_at: string;
  simulation_enabled: false;
  formal_data_ready: false;
  view_context: string | null;
  items: SourceInventoryItem[];
};
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const text = (value: unknown): value is string =>
  typeof value === 'string' &&
  value.length > 0 &&
  value.length <= 256 &&
  !Array.from(value).some((character) => character.charCodeAt(0) < 32);
const date = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^\d{4}-\d{2}-\d{2}$/.test(value) &&
  !value.startsWith('0000') &&
  Number.isFinite(Date.parse(`${value}T00:00:00Z`)) &&
  new Date(`${value}T00:00:00Z`).toISOString().slice(0, 10) === value;
const instant = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value) &&
  !value.startsWith('0000') &&
  Number.isFinite(Date.parse(value)) &&
  new Date(value).toISOString().slice(0, 19) === value.slice(0, 19);
const count = (value: unknown): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
// All accepted timestamps are UTC; retain microseconds when comparing their order.
const orderedInstant = (value: string) =>
  `${value.slice(0, 19)}.${(value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0')}`;
const blocker = (value: unknown): value is string =>
  typeof value === 'string' && /^[A-Z][A-Z0-9_]{0,95}$/.test(value);
const fields = [
  'category',
  'record_status',
  'evidence_id',
  'coverage_start',
  'coverage_end',
  'record_count',
  'received_at',
  'as_of',
  'source_published_at',
  'source_ids',
  'blockers',
  'collection_receipt',
];
const receiptFields = [
  'id',
  'calendar_snapshot_id',
  'request_start',
  'request_end',
  'request_started_at',
  'received_at',
  'registered_at',
  'stdout_bytes',
  'stdout_sha256',
  'metadata_sha256',
  'evidence_level',
];
const hash = (value: unknown): value is string =>
  typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const receiptMissing = 'CALENDAR_COLLECTION_RECEIPT_MISSING';
const receiptInvalid = 'CALENDAR_COLLECTION_RECEIPT_INVALID';
function validReceipt(value: Record<string, unknown>, checkedAt: string): boolean {
  const receipt = value.collection_receipt;
  const blockers = value.blockers as string[];
  if (value.category !== 'calendar' || value.record_status !== 'present')
    return (
      receipt === null && !blockers.includes(receiptMissing) && !blockers.includes(receiptInvalid)
    );
  if (receipt === null)
    return (
      value.received_at === null &&
      blockers.includes(receiptMissing) !== blockers.includes(receiptInvalid)
    );
  if (
    !object(receipt) ||
    Object.keys(receipt).length !== receiptFields.length ||
    !receiptFields.every((field) => field in receipt) ||
    !hash(receipt.id) ||
    !hash(receipt.calendar_snapshot_id) ||
    receipt.calendar_snapshot_id !== value.evidence_id ||
    receipt.evidence_level !== 'sdk_decoded_stdout_json' ||
    !hash(receipt.stdout_sha256) ||
    !hash(receipt.metadata_sha256) ||
    !count(receipt.stdout_bytes) ||
    receipt.stdout_bytes < 1 ||
    receipt.stdout_bytes > 2 * 1024 * 1024 ||
    !date(receipt.request_start) ||
    !date(receipt.request_end) ||
    receipt.request_start.slice(0, 4) < '1990' ||
    receipt.request_start.slice(0, 4) > '2100' ||
    receipt.request_start !== `${receipt.request_start.slice(0, 4)}-01-01` ||
    receipt.request_end !== `${receipt.request_start.slice(0, 4)}-12-31` ||
    !['request_started_at', 'received_at', 'registered_at'].every((field) =>
      instant(receipt[field]),
    ) ||
    receipt.received_at !== value.received_at ||
    receipt.received_at !== value.as_of ||
    blockers.includes(receiptMissing) ||
    blockers.includes(receiptInvalid)
  )
    return false;
  return (
    orderedInstant(receipt.request_started_at as string) <=
      orderedInstant(receipt.received_at as string) &&
    orderedInstant(receipt.received_at as string) <=
      orderedInstant(receipt.registered_at as string) &&
    orderedInstant(receipt.registered_at as string) <= orderedInstant(checkedAt)
  );
}
function validItem(value: unknown, checkedAt: string): value is SourceInventoryItem {
  if (
    !object(value) ||
    Object.keys(value).length !== fields.length ||
    !fields.every((field) => field in value) ||
    !SOURCE_CATEGORIES.includes(value.category as SourceCategory) ||
    typeof value.record_status !== 'string' ||
    !['present', 'missing', 'invalid'].includes(value.record_status) ||
    !(value.evidence_id === null || text(value.evidence_id)) ||
    !['coverage_start', 'coverage_end'].every(
      (field) => value[field] === null || date(value[field]),
    ) ||
    (value.coverage_start === null) !== (value.coverage_end === null) ||
    (typeof value.coverage_start === 'string' &&
      typeof value.coverage_end === 'string' &&
      value.coverage_start > value.coverage_end) ||
    !(value.record_count === null || count(value.record_count)) ||
    !['received_at', 'as_of', 'source_published_at'].every(
      (field) =>
        value[field] === null ||
        (instant(value[field]) && orderedInstant(value[field]) <= orderedInstant(checkedAt)),
    ) ||
    (typeof value.source_published_at === 'string' &&
      typeof value.received_at === 'string' &&
      orderedInstant(value.source_published_at) > orderedInstant(value.received_at)) ||
    !Array.isArray(value.source_ids) ||
    !value.source_ids.every(text) ||
    new Set(value.source_ids).size !== value.source_ids.length ||
    !Array.isArray(value.blockers) ||
    value.blockers.length === 0 ||
    !value.blockers.every(blocker) ||
    new Set(value.blockers).size !== value.blockers.length
  )
    return false;
  if (!validReceipt(value, checkedAt)) return false;
  if (value.record_status === 'present')
    return (
      text(value.evidence_id) &&
      date(value.coverage_start) &&
      date(value.coverage_end) &&
      count(value.record_count) &&
      value.record_count > 0 &&
      instant(value.as_of) &&
      (value.category !== 'market' ||
        (instant(value.received_at) &&
          orderedInstant(value.received_at) <= orderedInstant(value.as_of))) &&
      value.source_ids.length > 0
    );
  if (value.record_status === 'missing')
    return (
      [
        'evidence_id',
        'coverage_start',
        'coverage_end',
        'record_count',
        'received_at',
        'as_of',
        'source_published_at',
      ].every((field) => value[field] === null) && value.source_ids.length === 0
    );
  return true;
}
function boundEvidence(item: SourceInventoryItem, viewContext: unknown): boolean {
  if (item.record_status !== 'present') return true;
  if (item.category === 'market')
    return typeof viewContext === 'string' && item.evidence_id === viewContext.split(':')[1];
  if (item.category === 'calendar')
    return typeof item.evidence_id === 'string' && /^[a-f0-9]{64}$/.test(item.evidence_id);
  return true;
}
export class SourceInventoryError extends Error {
  constructor(public code: 'SOURCE_INVENTORY_INVALID' | 'SOURCE_INVENTORY_UNAVAILABLE') {
    super(code);
  }
}
export function parseSourceInventory(value: unknown, instrument: Instrument): SourceInventory {
  const topFields = [
    'contract',
    'instrument_id',
    'venue',
    'currency',
    'timezone',
    'checked_at',
    'simulation_enabled',
    'formal_data_ready',
    'view_context',
    'items',
  ];
  if (
    !object(value) ||
    Object.keys(value).length !== topFields.length ||
    !topFields.every((field) => field in value) ||
    value.contract !== 'simulation-source-inventory/v2' ||
    value.instrument_id !== instrument.id ||
    value.venue !== instrument.venue ||
    value.currency !== instrument.currency ||
    value.timezone !== instrument.timezone ||
    instrument.id.startsWith('TEST:') ||
    instrument.verification_status === 'fixture' ||
    value.simulation_enabled !== false ||
    value.formal_data_ready !== false ||
    !instant(value.checked_at) ||
    !(
      value.view_context === null ||
      (typeof value.view_context === 'string' &&
        value.view_context.length <= 256 &&
        /^v1:[a-f0-9]{64}:(?:[a-f0-9]{64}|none):[1-9]\d*$/.test(value.view_context))
    ) ||
    !Array.isArray(value.items) ||
    value.items.length !== SOURCE_CATEGORIES.length ||
    !value.items.every((entry) => validItem(entry, value.checked_at as string)) ||
    new Set(value.items.map((entry) => entry.category)).size !== SOURCE_CATEGORIES.length ||
    (value.items.some(
      (entry) =>
        ['market', 'calendar'].includes(entry.category) && entry.record_status === 'present',
    ) &&
      value.view_context === null) ||
    !value.items.every((entry) => boundEvidence(entry, value.view_context))
  )
    throw new SourceInventoryError('SOURCE_INVENTORY_INVALID');
  return value as SourceInventory;
}
export async function getSourceInventory(instrument: Instrument, signal?: AbortSignal) {
  let response: Response;
  try {
    response = await apiFetch(
      `/api/v1/simulations/sources?${new URLSearchParams({ instrument_id: instrument.id })}`,
      {
        signal,
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      },
    );
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new SourceInventoryError('SOURCE_INVENTORY_UNAVAILABLE');
  }
  if (!response.ok) throw new SourceInventoryError('SOURCE_INVENTORY_UNAVAILABLE');
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new SourceInventoryError('SOURCE_INVENTORY_INVALID');
  }
  return parseSourceInventory(value, instrument);
}
export function sourceInventoryError(error: unknown): string {
  return error instanceof SourceInventoryError && error.code === 'SOURCE_INVENTORY_INVALID'
    ? '来源库存未通过身份、模式或格式校验，未显示不可信记录。'
    : '暂时无法读取来源库存，原有数据门槛检查不受影响。';
}
