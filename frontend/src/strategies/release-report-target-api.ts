import { apiFetch } from '../platform/api-fetch';
import type { Release } from './api';
import { parseBacktestReport, type BacktestReport, type BacktestRun } from './backtest-api';
import { bindReleaseBacktestReport } from './release-backtest-report';
import { parseReleaseBacktestItem, releaseDirectoryMicros } from './release-directory-api';
import { parseFocusedRelease } from './release-focus-api';
import type { ReleaseReportTarget } from './strategy-links';

export type ReleaseBacktestReference = {
  contract: 'strategy-release-backtest/v1';
  release_id: string;
  instrument_id: string;
  scope: 'real' | 'fixture';
  config_hash: string;
  code_hash: string;
  checked_at: string;
  item: BacktestRun;
};
export class ReleaseReportTargetApiError extends Error {
  constructor(
    readonly code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'CHANGED' | 'UNAVAILABLE',
    readonly status = 0,
  ) {
    super('RELEASE_REPORT_TARGET_' + code);
    this.name = 'ReleaseReportTargetApiError';
  }
}
function fail(): never {
  throw new ReleaseReportTargetApiError('INVALID_RESPONSE', 502);
}
function abort(signal?: AbortSignal) {
  if (signal?.aborted) throw new DOMException('Cancelled report reference read', 'AbortError');
}
export function validReleaseReportTarget(value: unknown): value is ReleaseReportTarget {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const target = value as Record<string, unknown>;
  return (
    Object.keys(target).length === 2 &&
    Object.hasOwn(target, 'runId') &&
    Object.hasOwn(target, 'reportId') &&
    typeof target.runId === 'string' &&
    /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(target.runId) &&
    typeof target.reportId === 'string' &&
    /^[a-f0-9]{64}$/.test(target.reportId)
  );
}
function identity(release: Release, target: ReleaseReportTarget) {
  if (!validReleaseReportTarget(target))
    throw new ReleaseReportTargetApiError('INVALID_OPTIONS', 422);
  try {
    const instrumentId = release.config.instrument_ids[0];
    const scope = instrumentId.startsWith('TEST:') ? 'fixture' : 'real';
    parseFocusedRelease(release, { releaseId: release.id, instrumentId, scope });
    return { instrumentId, scope };
  } catch {
    throw new ReleaseReportTargetApiError('INVALID_OPTIONS', 422);
  }
}
export function parseReleaseBacktestReference(
  value: unknown,
  release: Release,
  target: ReleaseReportTarget,
): ReleaseBacktestReference {
  const selected = identity(release, target);
  const keys = [
    'contract',
    'release_id',
    'instrument_id',
    'scope',
    'config_hash',
    'code_hash',
    'checked_at',
    'item',
  ];
  if (
    !value ||
    typeof value !== 'object' ||
    Array.isArray(value) ||
    Object.keys(value).length !== keys.length ||
    !keys.every((key) => Object.hasOwn(value, key))
  )
    fail();
  const body = value as Record<string, unknown>;
  if (
    body.contract !== 'strategy-release-backtest/v1' ||
    body.release_id !== release.id ||
    body.instrument_id !== selected.instrumentId ||
    body.scope !== selected.scope ||
    body.config_hash !== release.config_hash ||
    body.code_hash !== release.code_hash
  )
    fail();
  try {
    const run = parseReleaseBacktestItem(body.item, release, body.checked_at);
    if (run.id !== target.runId || run.report_id !== target.reportId || run.status !== 'succeeded')
      fail();
    return body as ReleaseBacktestReference;
  } catch {
    return fail();
  }
}
export async function getReleaseBacktestReference(
  release: Release,
  target: ReleaseReportTarget,
  signal?: AbortSignal,
): Promise<ReleaseBacktestReference> {
  abort(signal);
  const selected = identity(release, target);
  const query = new URLSearchParams({
    scope: selected.scope,
    instrument_id: selected.instrumentId,
    report_id: target.reportId,
  });
  const value = await readJson(
    `/api/v1/strategies/releases/${release.id}/backtests/${target.runId}?${query}`,
    signal,
  );
  abort(signal);
  return parseReleaseBacktestReference(value, release, target);
}
async function readJson(path: string, signal?: AbortSignal): Promise<unknown> {
  abort(signal);
  let response: Response;
  try {
    response = await apiFetch(path, {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch {
    abort(signal);
    throw new ReleaseReportTargetApiError('UNAVAILABLE');
  }
  abort(signal);
  if (response.status !== 200)
    throw new ReleaseReportTargetApiError(
      response.status === 409 ? 'CHANGED' : 'UNAVAILABLE',
      response.status,
    );
  try {
    if (
      response.redirected ||
      !/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') ?? '') ||
      !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '')
    )
      fail();
    const body = await response.text();
    abort(signal);
    if (new TextEncoder().encode(body).length > 8 * 1024 * 1024) fail();
    const result: unknown = JSON.parse(body);
    abort(signal);
    return result;
  } catch (error) {
    abort(signal);
    if (error instanceof ReleaseReportTargetApiError) throw error;
    return fail();
  }
}
export async function getTargetedReleaseReport(
  release: Release,
  target: ReleaseReportTarget,
  signal?: AbortSignal,
): Promise<{ reference: ReleaseBacktestReference; report: BacktestReport }> {
  const reference = await getReleaseBacktestReference(release, target, signal);
  abort(signal);
  const value = await readJson(`/api/v1/backtests/reports/${target.reportId}`, signal);
  try {
    const report = bindReleaseBacktestReport(
      parseBacktestReport(value, reference.item),
      release,
      reference.item,
    );
    abort(signal);
    const created = releaseDirectoryMicros(report.created_at);
    const checked = releaseDirectoryMicros(reference.checked_at);
    if (created === null || checked === null || created > checked) fail();
    return { reference, report };
  } catch {
    abort(signal);
    return fail();
  }
}
export function releaseReportTargetError(error: unknown): string {
  if (error instanceof ReleaseReportTargetApiError) {
    if ([403, 404].includes(error.status)) return '原任务不可读取或不属于此发布，未读取替代报告。';
    if (error.code === 'CHANGED') return '原任务与指定报告已不匹配，未替换为其他版本。';
    if (error.code === 'INVALID_RESPONSE' || error.code === 'INVALID_OPTIONS')
      return '任务、报告或发布身份未通过核验，已撤下旧内容。';
  }
  return '此固定报告尚未读取完成；可以明确重试，不会自动换成其他报告。';
}
