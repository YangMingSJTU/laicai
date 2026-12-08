import { apiFetch } from './api-fetch';
import { EXPECTED_API_SCHEMA } from './api-runtime';
import { restorePreviewId } from './restore-preview-mode';

export type RestorePreviewStatus = {
  contract: 'restore-preview-status/v1';
  application_mode: 'restore_preview';
  preview_id: string;
  restore_id: string;
  backup_id: string;
  schema_revision: typeof EXPECTED_API_SCHEMA;
  archive_completed_at: string;
  started_at: string;
  checked_at: string;
  origin: string;
  target_fingerprint: string;
  read_scope: ['market', 'fixed_release', 'fixed_experiment_report'];
  read_only: true;
  worker_started: false;
};

const keys = [
  'contract',
  'application_mode',
  'preview_id',
  'restore_id',
  'backup_id',
  'schema_revision',
  'archive_completed_at',
  'started_at',
  'checked_at',
  'origin',
  'target_fingerprint',
  'read_scope',
  'read_only',
  'worker_started',
] as const;

function ticks(value: unknown): bigint {
  if (typeof value !== 'string') throw new Error('RESTORE_PREVIEW_INVALID_RESPONSE');
  const match = /^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(value);
  if (!match) throw new Error('RESTORE_PREVIEW_INVALID_RESPONSE');
  const parsed = Date.parse(`${match[1]}Z`);
  if (!Number.isFinite(parsed) || new Date(parsed).toISOString().slice(0, 19) !== match[1])
    throw new Error('RESTORE_PREVIEW_INVALID_RESPONSE');
  return BigInt(parsed) * 1000n + BigInt((match[2] ?? '').padEnd(6, '0'));
}

export function parseRestorePreviewStatus(
  value: unknown,
  expectedId: string,
): RestorePreviewStatus {
  const invalid = () => new Error('RESTORE_PREVIEW_INVALID_RESPONSE');
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw invalid();
  const row = value as Record<string, unknown>;
  if (
    Object.keys(row).length !== keys.length ||
    !keys.every((key) => Object.hasOwn(row, key)) ||
    row.contract !== 'restore-preview-status/v1' ||
    row.application_mode !== 'restore_preview' ||
    row.schema_revision !== EXPECTED_API_SCHEMA ||
    row.preview_id !== expectedId ||
    !/^[0-9a-f]{32}$/.test(expectedId) ||
    !['preview_id', 'restore_id', 'backup_id'].every(
      (key) => typeof row[key] === 'string' && /^[0-9a-f]{32}$/.test(row[key]),
    ) ||
    typeof row.target_fingerprint !== 'string' ||
    !/^[0-9a-f]{64}$/.test(row.target_fingerprint) ||
    row.origin !== location.origin ||
    !/^http:\/\/127\.0\.0\.1:[1-9][0-9]{3,4}$/.test(String(row.origin)) ||
    row.read_only !== true ||
    row.worker_started !== false ||
    !Array.isArray(row.read_scope) ||
    JSON.stringify(row.read_scope) !==
      JSON.stringify(['market', 'fixed_release', 'fixed_experiment_report'])
  )
    throw invalid();
  if (
    !(
      ticks(row.archive_completed_at) <= ticks(row.started_at) &&
      ticks(row.started_at) <= ticks(row.checked_at)
    )
  )
    throw invalid();
  return row as RestorePreviewStatus;
}

export async function getRestorePreviewStatus(signal: AbortSignal): Promise<RestorePreviewStatus> {
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  if (!restorePreviewId) throw new Error('RESTORE_PREVIEW_INVALID_IDENTITY');
  const response = await apiFetch('/api/v1/restore-preview', {
    method: 'GET',
    cache: 'no-store',
    redirect: 'error',
    signal,
    headers: { Accept: 'application/json' },
  });
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  if (
    response.status !== 200 ||
    response.redirected ||
    response.headers.get('content-type')?.split(';')[0].trim() !== 'application/json' ||
    response.headers.get('cache-control') !== 'no-store' ||
    response.headers.get('x-content-type-options') !== 'nosniff'
  )
    throw new Error('RESTORE_PREVIEW_UNAVAILABLE');
  if (!response.body) throw new Error('RESTORE_PREVIEW_INVALID_RESPONSE');
  const reader = response.body.getReader();
  const pieces: Uint8Array[] = [];
  let size = 0;
  let failed = false;
  let failure: unknown;
  try {
    while (true) {
      const item = await reader.read();
      if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
      if (item.done) break;
      size += item.value.byteLength;
      if (size > 16384) throw new Error('RESTORE_PREVIEW_INVALID_RESPONSE');
      pieces.push(item.value);
    }
  } catch (error) {
    failed = true;
    failure = error;
  }
  try {
    await reader.cancel();
  } catch (error) {
    if (!failed) failure = error;
    failed = true;
  }
  try {
    reader.releaseLock();
  } catch (error) {
    if (!failed) failure = error;
    failed = true;
  }
  if (failed) throw failure;
  if (!size) throw new Error('RESTORE_PREVIEW_INVALID_RESPONSE');
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const piece of pieces) {
    bytes.set(piece, offset);
    offset += piece.byteLength;
  }
  return parseRestorePreviewStatus(
    JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)),
    restorePreviewId,
  );
}
