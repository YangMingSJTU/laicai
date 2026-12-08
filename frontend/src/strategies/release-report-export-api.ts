import { apiFetch } from '../platform/api-fetch';
import { attachHostJournalRegistration } from '../platform/host-journal-export-registration';
import type { Release } from './api';
import { parseBacktestReport, type BacktestReport } from './backtest-api';
import { bindReleaseBacktestReport } from './release-backtest-report';
import {
  parseReleaseBacktestReference,
  type ReleaseBacktestReference,
} from './release-report-target-api';
import { releaseDirectoryMicros } from './release-directory-api';

export type ReleaseReportExportFormat = 'json' | 'csv';
export class ReleaseReportExportApiError extends Error {
  constructor(
    readonly code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'FORBIDDEN' | 'UNAVAILABLE',
    readonly status = 0,
  ) {
    super('RELEASE_REPORT_EXPORT_' + code);
    this.name = 'ReleaseReportExportApiError';
  }
}
const LIMIT = 8 * 1024 * 1024;
const MIME = { json: 'application/json', csv: 'text/csv' } as const;
const COLUMNS = [
  'report_id',
  'kind',
  'data_mode',
  'quality',
  'release_id',
  'instrument_id',
  'currency',
  'unit',
  'as_of',
  'known_at',
  'strategy_nav',
  'benchmark_nav',
  'strategy_equity',
  'benchmark_equity',
  'strategy_return',
  'benchmark_return',
] as const;
function fail(): never {
  throw new ReleaseReportExportApiError('INVALID_RESPONSE', 502);
}
function abort(signal?: AbortSignal) {
  if (signal?.aborted) throw new DOMException('Cancelled fixed report export', 'AbortError');
}
/** JSON value identity retains fields, types, arrays and exact decimal strings. */
function canonical(value: unknown, active = new Set<object>(), depth = 0): string {
  if (depth > 64) throw new Error('INVALID_JSON_VALUE');
  if (value === null || typeof value === 'string' || typeof value === 'boolean')
    return JSON.stringify(value);
  if (typeof value === 'number') {
    if (
      !Number.isFinite(value) ||
      Object.is(value, -0) ||
      (Number.isInteger(value) && !Number.isSafeInteger(value))
    )
      throw new Error('INVALID_JSON_NUMBER');
    return JSON.stringify(value);
  }
  if (typeof value !== 'object' || active.has(value) || Object.getOwnPropertySymbols(value).length)
    throw new Error('INVALID_JSON_VALUE');
  const descriptors = Object.getOwnPropertyDescriptors(value);
  active.add(value);
  try {
    if (Array.isArray(value)) {
      if (
        Object.keys(value).length !== value.length ||
        Object.keys(descriptors).length !== value.length + 1
      )
        throw new Error('INVALID_JSON_ARRAY');
      return (
        '[' +
        Array.from({ length: value.length }, (_, index) => {
          if (!Object.hasOwn(descriptors[index], 'value')) throw new Error('INVALID_JSON_VALUE');
          return canonical(descriptors[index].value, active, depth + 1);
        }).join(',') +
        ']'
      );
    }
    if (![Object.prototype, null].includes(Object.getPrototypeOf(value)))
      throw new Error('INVALID_JSON_OBJECT');
    return (
      '{' +
      Object.keys(descriptors)
        .sort()
        .map((key) => {
          const entry = descriptors[key];
          if (!entry.enumerable || !Object.hasOwn(entry, 'value'))
            throw new Error('INVALID_JSON_VALUE');
          return JSON.stringify(key) + ':' + canonical(entry.value, active, depth + 1);
        })
        .join(',') +
      '}'
    );
  } finally {
    active.delete(value);
  }
}
function parseJson(text: string): unknown {
  const value: unknown = JSON.parse(text);
  // JSON.parse alone discards duplicate fields, including escaped duplicate keys.
  const stack: { object: boolean; keys: Set<string>; key: boolean }[] = [];
  for (let i = 0; i < text.length; i++) {
    const token = text[i];
    if (token === '"') {
      const start = i++;
      for (; i < text.length; i++) {
        if (text[i] === '\\') i++;
        else if (text[i] === '"') break;
      }
      const current = stack.at(-1);
      if (current?.object && current.key) {
        const key = JSON.parse(text.slice(start, i + 1)) as string;
        if (current.keys.has(key)) throw new Error('DUPLICATE_JSON_FIELD');
        current.keys.add(key);
        current.key = false;
      }
    } else if (token === '{' || token === '[')
      stack.push({ object: token === '{', keys: new Set(), key: token === '{' });
    else if (token === '}' || token === ']') stack.pop();
    else if (token === ',' && stack.at(-1)?.object) stack.at(-1)!.key = true;
  }
  return value;
}
function cell(value: string | null) {
  const text = value ?? '';
  return /[",\r\n]/.test(text) ? '"' + text.replaceAll('"', '""') + '"' : text;
}
function returnValue(point: object, key: string): string | null {
  if (!Object.hasOwn(point, key)) throw new Error('MISSING_CSV_RETURN');
  const value: unknown = (point as Record<string, unknown>)[key];
  if (
    value !== null &&
    (typeof value !== 'string' || value.length > 128 || !/^-?\d+(?:\.\d+)?$/.test(value))
  )
    throw new Error('INVALID_CSV_RETURN');
  return value as string | null;
}
function csv(report: BacktestReport) {
  const input = report.result.manifest.input;
  const rows: (string | null)[][] = [[...COLUMNS]];
  for (const point of report.result.series)
    rows.push([
      report.id,
      report.kind,
      report.data_mode,
      report.result.research_quality,
      report.release_id,
      input.instrument_id,
      input.currency,
      'nav=ratio;equity=currency',
      point.as_of,
      point.known_at,
      point.strategy.nav,
      point.benchmark.nav,
      point.strategy.equity,
      point.benchmark.equity,
      returnValue(point, 'strategy_daily_return'),
      returnValue(point, 'benchmark_daily_return'),
    ]);
  return new TextEncoder().encode(
    '\uFEFF' + rows.map((row) => row.map(cell).join(',') + '\r\n').join(''),
  );
}
function publicOnly(report: BacktestReport) {
  const input = report.result.manifest.input;
  if (['bars', 'dividends', 'splits'].some((key) => Object.hasOwn(input, key)))
    throw new Error('PRIVATE_REPORT_INPUT');
  if (input.calendar !== undefined) {
    if (
      !input.calendar ||
      typeof input.calendar !== 'object' ||
      Array.isArray(input.calendar) ||
      Object.hasOwn(input.calendar, 'sessions')
    )
      throw new Error('PRIVATE_REPORT_CALENDAR');
  }
  for (const account of [report.result.strategy_account, report.result.benchmark_account]) {
    const value = account as Record<string, unknown>;
    if (Object.hasOwn(value, 'entitlements')) throw new Error('PRIVATE_REPORT_ENTITLEMENTS');
    if (Object.hasOwn(value, 'orders')) {
      if (!Array.isArray(value.orders)) throw new Error('INVALID_PUBLIC_ORDERS');
      for (const order of value.orders) {
        if (
          !order ||
          typeof order !== 'object' ||
          Array.isArray(order) ||
          Object.hasOwn(order, 'evidence')
        )
          throw new Error('PRIVATE_REPORT_EVIDENCE');
        if (
          order.request !== undefined &&
          (!order.request ||
            typeof order.request !== 'object' ||
            Array.isArray(order.request) ||
            Object.keys(order.request).some((key) => /^historical_volume(?:_|$)/.test(key)))
        )
          throw new Error('PRIVATE_REPORT_VOLUME');
      }
    }
  }
}
function snapshot(
  release: Release,
  reference: ReleaseBacktestReference,
  report: BacktestReport,
  format: ReleaseReportExportFormat,
) {
  try {
    if (format !== 'json' && format !== 'csv') throw new Error('INVALID_FORMAT');
    const frozenRelease = JSON.parse(canonical(release)) as Release;
    const frozenReference = JSON.parse(canonical(reference)) as ReleaseBacktestReference;
    const expected = canonical(report);
    if (new TextEncoder().encode(expected).length > LIMIT) throw new Error('OVERSIZED_REPORT');
    const frozenReport = JSON.parse(expected) as BacktestReport;
    parseReleaseBacktestReference(frozenReference, frozenRelease, {
      runId: frozenReport.run_id,
      reportId: frozenReport.id,
    });
    bindReleaseBacktestReport(
      parseBacktestReport(frozenReport, frozenReference.item),
      frozenRelease,
      frozenReference.item,
    );
    publicOnly(frozenReport);
    const created = releaseDirectoryMicros(frozenReport.created_at),
      checked = releaseDirectoryMicros(frozenReference.checked_at);
    if (created === null || checked === null || created > checked)
      throw new Error('INVALID_REPORT_CLOCK');
    const expectedCsv = format === 'csv' ? csv(frozenReport) : null;
    if (expectedCsv && expectedCsv.length > LIMIT) throw new Error('OVERSIZED_CSV');
    return { id: frozenReport.id, expected, expectedCsv };
  } catch {
    throw new ReleaseReportExportApiError('INVALID_OPTIONS', 422);
  }
}
function validate(
  bytes: Uint8Array,
  sealed: ReturnType<typeof snapshot>,
  format: ReleaseReportExportFormat,
) {
  try {
    if (
      !ArrayBuffer.isView(bytes) ||
      Object.prototype.toString.call(bytes) !== '[object Uint8Array]' ||
      !bytes.length ||
      bytes.length > LIMIT
    )
      fail();
    if (format === 'csv') {
      const expected = sealed.expectedCsv!;
      if (
        bytes.length !== expected.length ||
        bytes.some((value, index) => value !== expected[index])
      )
        fail();
    } else {
      const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
      if (canonical(parseJson(text)) !== sealed.expected) fail();
    }
  } catch (error) {
    if (error instanceof ReleaseReportExportApiError) throw error;
    return fail();
  }
}
/** Pure byte admission; no IO, permission grant, formatting or alternative-report lookup. */
export function validateReleaseReportExport(
  bytes: Uint8Array,
  release: Release,
  reference: ReleaseBacktestReference,
  report: BacktestReport,
  format: ReleaseReportExportFormat,
): void {
  validate(bytes, snapshot(release, reference, report, format), format);
}
export async function exportReleaseReport(
  release: Release,
  reference: ReleaseBacktestReference,
  report: BacktestReport,
  format: ReleaseReportExportFormat,
  signal?: AbortSignal,
): Promise<Blob> {
  abort(signal);
  const sealed = snapshot(release, reference, report, format);
  abort(signal);
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/backtests/reports/${sealed.id}/export?format=${format}`, {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: MIME[format] },
      signal,
    });
  } catch {
    abort(signal);
    throw new ReleaseReportExportApiError('UNAVAILABLE');
  }
  abort(signal);
  if (response.status !== 200)
    throw new ReleaseReportExportApiError(
      response.status === 403 ? 'FORBIDDEN' : 'UNAVAILABLE',
      response.status,
    );
  try {
    const contentType = response.headers.get('content-type') ?? '';
    const type =
      format === 'json'
        ? /^application\/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?$/i
        : /^text\/csv(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?$/i;
    if (
      response.redirected ||
      !type.test(contentType) ||
      !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '') ||
      response.headers.get('x-content-type-options')?.toLowerCase() !== 'nosniff' ||
      response.headers.get('content-disposition') !==
        `attachment; filename="backtest-${sealed.id}.${format}"`
    )
      fail();
    const buffer = await response.arrayBuffer();
    abort(signal);
    validate(new Uint8Array(buffer), sealed, format);
    abort(signal);
    return attachHostJournalRegistration(
      new Blob([buffer], { type: MIME[format] }),
      response.headers,
    );
  } catch (error) {
    abort(signal);
    if (error instanceof ReleaseReportExportApiError) throw error;
    return fail();
  }
}
export function releaseReportExportError(error: unknown): string {
  if (error instanceof ReleaseReportExportApiError) {
    if (error.code === 'FORBIDDEN') return '服务端未允许此报告导出，未生成下载文件。';
    if (error.status === 404) return '指定报告当前不可读取，未生成替代下载。';
    if (error.code === 'INVALID_OPTIONS' || error.code === 'INVALID_RESPONSE')
      return '导出内容、报告身份或下载格式未通过核验，未生成下载文件。';
  }
  return '此固定报告导出尚未完成；可以明确重试，不会改用其他报告。';
}
