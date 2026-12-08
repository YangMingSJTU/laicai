import { apiFetch } from '../platform/api-fetch';
import { MarketApiError, type Section } from './api';

export type FundDistribution = {
  id: string;
  announced_on: string;
  record_date: string;
  ex_date: string;
  payment_date: string;
  cash_per_unit: string;
  currency: 'CNY';
  document_sha256: string;
  document_url: string;
  received_at: string;
};
export type DistributionSummary = {
  record_count: number;
  coverage_start: string;
  coverage_end: string;
  history_complete: false;
  ttm_cash_per_unit: null;
  distribution_yield_ttm: null;
};
export type PublishedDistributions = {
  instrument_id: string;
  data_mode: 'real';
  quality: { status: 'partial'; reason_code: 'DISCLOSURE_RECORDS_ONLY'; reason: string };
  snapshot_id: string;
  items: FundDistribution[];
  summary: DistributionSummary;
  as_of: string;
  next_cursor: string | null;
};
export type Distributions = PublishedDistributions | Section;
export type DistributionPageRequest = {
  cursor: string;
  snapshot: PublishedDistributions;
  seenIds: string[];
  lastItem: FundDistribution;
};

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function exact(value: Record<string, unknown>, keys: string[]): boolean {
  return Object.keys(value).length === keys.length && keys.every((key) => key in value);
}
function text(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}
function hash(value: unknown): value is string {
  return typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
}
function date(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(value).toISOString().slice(0, 10) === value
  );
}
function timestamp(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    /^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.test(
      value,
    ) &&
    date(value.slice(0, 10)) &&
    Number.isFinite(Date.parse(value))
  );
}
function cursor(value: unknown): value is string {
  return typeof value === 'string' && /^[A-Za-z0-9_-]{1,2048}={0,2}$/.test(value);
}
function micros(value: string): bigint {
  const fraction = value.match(/\.(\d+)/)?.[1] ?? '';
  return BigInt(Date.parse(value)) * 1000n + BigInt(fraction.padEnd(6, '0').slice(3));
}
function officialDocument(value: unknown, id: string, announcedOn: string): value is string {
  if (typeof value !== 'string' || value.length > 256) return false;
  try {
    const url = new URL(value);
    const symbol = id.split(':')[1];
    return (
      url.origin === 'https://www.sse.com.cn' &&
      !url.username &&
      !url.password &&
      !url.search &&
      !url.hash &&
      /^\d{6}$/.test(symbol) &&
      new RegExp(
        `^/disclosure/fund/announcement/c/(?:new/)?${announcedOn}/${symbol}_${announcedOn.replaceAll('-', '')}_[A-Za-z0-9_]+\\.pdf$`,
      ).test(url.pathname) &&
      url.href === value
    );
  } catch {
    return false;
  }
}
function item(value: unknown, id: string): value is FundDistribution {
  return (
    object(value) &&
    exact(value, [
      'id',
      'announced_on',
      'record_date',
      'ex_date',
      'payment_date',
      'cash_per_unit',
      'currency',
      'document_sha256',
      'document_url',
      'received_at',
    ]) &&
    hash(value.id) &&
    ['announced_on', 'record_date', 'ex_date', 'payment_date'].every((key) => date(value[key])) &&
    String(value.announced_on) <= String(value.record_date) &&
    String(value.record_date) <= String(value.ex_date) &&
    String(value.ex_date) <= String(value.payment_date) &&
    typeof value.cash_per_unit === 'string' &&
    /^(?:0|[1-9]\d{0,3})(?:\.\d{1,8})?$/.test(value.cash_per_unit) &&
    Number(value.cash_per_unit) <= 1000 &&
    /[1-9]/.test(value.cash_per_unit) &&
    value.currency === 'CNY' &&
    hash(value.document_sha256) &&
    officialDocument(value.document_url, id, String(value.announced_on)) &&
    timestamp(value.received_at) &&
    micros(value.received_at) >= micros(`${value.announced_on}T00:00:00+08:00`)
  );
}
function summary(value: unknown): value is DistributionSummary {
  return (
    object(value) &&
    exact(value, [
      'record_count',
      'coverage_start',
      'coverage_end',
      'history_complete',
      'ttm_cash_per_unit',
      'distribution_yield_ttm',
    ]) &&
    Number.isSafeInteger(value.record_count) &&
    Number(value.record_count) >= 0 &&
    date(value.coverage_start) &&
    date(value.coverage_end) &&
    value.coverage_start <= value.coverage_end &&
    value.history_complete === false &&
    value.ttm_cash_per_unit === null &&
    value.distribution_yield_ttm === null
  );
}
function unavailable(value: Record<string, unknown>): value is Section {
  return (
    exact(value, [
      'instrument_id',
      'data_mode',
      'quality',
      'items',
      'summary',
      'next_cursor',
      'as_of',
    ]) &&
    object(value.quality) &&
    exact(value.quality, ['status', 'reason_code', 'reason']) &&
    value.quality.status === 'not_connected' &&
    text(value.quality.reason_code) &&
    text(value.quality.reason) &&
    Array.isArray(value.items) &&
    value.items.length === 0 &&
    value.summary === null &&
    value.next_cursor === null &&
    value.as_of === null
  );
}
export function precedes(left: FundDistribution, right: FundDistribution): boolean {
  return (
    left.announced_on > right.announced_on ||
    (left.announced_on === right.announced_on && left.id > right.id)
  );
}
function valid(value: unknown, id: string, page?: DistributionPageRequest): value is Distributions {
  if (!object(value) || value.instrument_id !== id) return false;
  if (value.data_mode === 'unavailable') return !page && unavailable(value);
  if (
    !exact(value, [
      'instrument_id',
      'data_mode',
      'quality',
      'snapshot_id',
      'items',
      'summary',
      'as_of',
      'next_cursor',
    ]) ||
    value.data_mode !== 'real' ||
    !/^XSHG:\d{6}$/.test(id) ||
    !object(value.quality) ||
    !exact(value.quality, ['status', 'reason_code', 'reason']) ||
    value.quality.status !== 'partial' ||
    value.quality.reason_code !== 'DISCLOSURE_RECORDS_ONLY' ||
    !text(value.quality.reason) ||
    !hash(value.snapshot_id) ||
    !summary(value.summary) ||
    !timestamp(value.as_of) ||
    !(value.next_cursor === null || cursor(value.next_cursor)) ||
    value.next_cursor === page?.cursor ||
    !Array.isArray(value.items) ||
    value.items.length > 20 ||
    !value.items.every((entry) => item(entry, id))
  )
    return false;
  const items = value.items as FundDistribution[];
  const frozenSummary = value.summary;
  const loaded = (page?.seenIds.length ?? 0) + items.length;
  if (
    new Set(items.map((entry) => entry.id)).size !== items.length ||
    !items.every(
      (entry, index) =>
        entry.announced_on >= frozenSummary.coverage_start &&
        entry.announced_on <= frozenSummary.coverage_end &&
        micros(entry.received_at) <= micros(String(value.as_of)) &&
        (index === 0 || precedes(items[index - 1], entry)),
    ) ||
    loaded > value.summary.record_count ||
    (value.next_cursor === null
      ? loaded !== value.summary.record_count
      : loaded >= value.summary.record_count) ||
    (value.summary.record_count > 0 && items.length === 0)
  )
    return false;
  return (
    !page ||
    (value.snapshot_id === page.snapshot.snapshot_id &&
      value.as_of === page.snapshot.as_of &&
      Object.keys(frozenSummary).every(
        (key) =>
          frozenSummary[key as keyof DistributionSummary] ===
          page.snapshot.summary[key as keyof DistributionSummary],
      ) &&
      items.every((entry) => !page.seenIds.includes(entry.id)) &&
      precedes(page.lastItem, items[0]))
  );
}

function validPageRequest(value: unknown, id: string): value is DistributionPageRequest {
  if (
    !object(value) ||
    !exact(value, ['cursor', 'snapshot', 'seenIds', 'lastItem']) ||
    !cursor(value.cursor) ||
    !valid(value.snapshot, id) ||
    value.snapshot.data_mode !== 'real' ||
    value.snapshot.next_cursor === null ||
    !Array.isArray(value.seenIds) ||
    !value.seenIds.every(hash) ||
    new Set(value.seenIds).size !== value.seenIds.length ||
    value.seenIds.length < value.snapshot.items.length ||
    value.seenIds.length >= value.snapshot.summary.record_count ||
    !item(value.lastItem, id)
  )
    return false;
  const { snapshot, seenIds, lastItem } = value;
  const firstTail = snapshot.items.at(-1)!;
  if (
    snapshot.items.some((row, index) => seenIds[index] !== row.id) ||
    seenIds.at(-1) !== lastItem.id ||
    lastItem.announced_on < snapshot.summary.coverage_start ||
    lastItem.announced_on > snapshot.summary.coverage_end ||
    micros(lastItem.received_at) > micros(snapshot.as_of)
  )
    return false;
  if (seenIds.length === snapshot.items.length)
    return (
      value.cursor === snapshot.next_cursor &&
      Object.keys(firstTail).every(
        (key) =>
          firstTail[key as keyof FundDistribution] === lastItem[key as keyof FundDistribution],
      )
    );
  return value.cursor !== snapshot.next_cursor && precedes(firstTail, lastItem);
}

/** Recheck an admitted prefix; opaque cursors do not expose private sequence numbers. */
export function validateDistributionPages(
  pages: readonly Distributions[],
  instrumentId: string,
): void {
  if (!Array.isArray(pages) || pages.length === 0 || !valid(pages[0], instrumentId))
    throw new MarketApiError('INVALID_RESPONSE');
  const first = pages[0];
  if (first.data_mode !== 'real') {
    if (pages.length !== 1) throw new MarketApiError('INVALID_RESPONSE');
    return;
  }
  const seenIds = first.items.map((row) => row.id);
  const cursors = new Set(first.next_cursor === null ? [] : [first.next_cursor]);
  let previous = first;
  for (const page of pages.slice(1)) {
    if (
      previous.next_cursor === null ||
      !valid(page, instrumentId, {
        cursor: previous.next_cursor,
        snapshot: first,
        seenIds,
        lastItem: previous.items.at(-1)!,
      }) ||
      page.data_mode !== 'real' ||
      (page.next_cursor !== null && cursors.has(page.next_cursor))
    )
      throw new MarketApiError('INVALID_RESPONSE');
    if (page.next_cursor !== null) cursors.add(page.next_cursor);
    seenIds.push(...page.items.map((row) => row.id));
    previous = page;
  }
}

function aborted(signal?: AbortSignal): void {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
}

export async function getDistributions(
  id: string,
  page?: DistributionPageRequest,
  signal?: AbortSignal,
): Promise<Distributions> {
  aborted(signal);
  if (page !== undefined && !validPageRequest(page, id))
    throw new MarketApiError('INVALID_RESPONSE');
  const params = new URLSearchParams({ limit: '20' });
  if (page) params.set('cursor', page.cursor);
  let response: Response;
  try {
    response = await apiFetch(
      `/api/v1/instruments/${encodeURIComponent(id)}/distributions?${params}`,
      {
        headers: { Accept: 'application/json' },
        cache: 'no-store',
        signal,
      },
    );
  } catch (error) {
    aborted(signal);
    if (object(error) && error.name === 'AbortError') throw error;
    throw new MarketApiError('CONNECTION_FAILED');
  }
  aborted(signal);
  if (!response.ok) {
    let code = 'REQUEST_FAILED';
    try {
      const body: unknown = await response.json();
      if (object(body) && object(body.detail) && text(body.detail.code)) code = body.detail.code;
    } catch {
      aborted(signal);
      // Never display a proxy body, SQL or provider diagnostics.
    }
    aborted(signal);
    throw new MarketApiError(code, response.status);
  }
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    aborted(signal);
    throw new MarketApiError('INVALID_RESPONSE', response.status);
  }
  aborted(signal);
  if (!valid(value, id, page)) throw new MarketApiError('INVALID_RESPONSE', response.status);
  return value;
}
