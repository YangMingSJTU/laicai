import { apiFetch } from './api-fetch';

export type BackupScheduleReason =
  | 'SCHEDULE_UNAVAILABLE'
  | 'SCHEDULE_INVALID'
  | 'SCHEDULE_TARGET_CHANGED'
  | 'SCHEDULE_UNSUPPORTED';
export type BackupTaskState =
  | 'absent'
  | 'ready'
  | 'running'
  | 'disabled'
  | 'queued'
  | 'mismatch'
  | 'unavailable';
export type BackupSchedulePlan = {
  id: string;
  created_at: string;
  task_state: BackupTaskState;
  next_run_at: string | null;
  local_time: '03:00';
  timezone: 'Asia/Shanghai';
  session_required: true;
  retention_days: 30;
  host_journal_binding: 'disabled' | 'configured' | 'unconfirmed';
};
export type BackupScheduleRun = {
  id: string;
  started_at: string;
  finished_at: string | null;
  status: 'running' | 'created' | 'not_due' | 'rejected' | 'unconfirmed';
  reason_code: null | 'SCHEDULE_RUN_REJECTED' | 'SCHEDULE_OUTCOME_UNCONFIRMED';
  backup_id: string | null;
};
export type BackupScheduleArchive = {
  id: string;
  completed_at: string;
  verification: 'toc_only';
};
export type BackupScheduleStatus = {
  contract: 'local-backup-schedule-status/v2';
  checked_at: string;
} & (
  | {
      state: 'unconfigured';
      reason_code: null;
      plan: null;
      last_run: null;
      last_archive: null;
    }
  | {
      state: 'unavailable';
      reason_code: BackupScheduleReason;
      plan: null;
      last_run: null;
      last_archive: null;
    }
  | {
      state: 'available';
      reason_code: null;
      plan: BackupSchedulePlan;
      last_run: BackupScheduleRun | null;
      last_archive: BackupScheduleArchive | null;
    }
);

export class BackupScheduleError extends Error {
  constructor(readonly code: 'UNAVAILABLE' | 'FORBIDDEN' | 'INVALID_RESPONSE') {
    super(code);
    this.name = 'BackupScheduleError';
  }
}
const invalid = (): never => {
  throw new BackupScheduleError('INVALID_RESPONSE');
};
const id = (value: unknown): value is string =>
  typeof value === 'string' && value.length === 32 && /^[0-9a-f]{32}$/.test(value);
function exact(value: unknown, names: string[]): asserts value is Record<string, unknown> {
  if (
    !value ||
    typeof value !== 'object' ||
    Array.isArray(value) ||
    ![Object.prototype, null].includes(Object.getPrototypeOf(value)) ||
    Object.keys(value).length !== names.length ||
    !names.every((name) => Object.hasOwn(value, name))
  )
    invalid();
}
const oneOf = <T extends string>(value: unknown, values: readonly T[]): value is T =>
  typeof value === 'string' && values.includes(value as T);

// Preserve the original UTC text and compare microseconds without Date's millisecond truncation.
function utc(value: unknown): bigint {
  if (typeof value !== 'string') return invalid();
  const match =
    /^(\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(
      value,
    );
  if (!match || value.startsWith('0000')) return invalid();
  const seconds = Date.parse(`${match[1]}Z`);
  if (!Number.isFinite(seconds) || new Date(seconds).toISOString().slice(0, 19) !== match[1])
    return invalid();
  return BigInt(seconds) * 1000n + BigInt((match[2] ?? '').padEnd(6, '0'));
}
function evidenceClock(value: unknown, checked: bigint): string {
  if (utc(value) > checked) return invalid();
  return value as string;
}
function plan(value: unknown, checked: bigint): BackupSchedulePlan {
  exact(value, [
    'id',
    'created_at',
    'task_state',
    'next_run_at',
    'local_time',
    'timezone',
    'session_required',
    'retention_days',
    'host_journal_binding',
  ]);
  if (
    !id(value.id) ||
    !oneOf(value.task_state, [
      'absent',
      'ready',
      'running',
      'disabled',
      'queued',
      'mismatch',
      'unavailable',
    ]) ||
    value.local_time !== '03:00' ||
    value.timezone !== 'Asia/Shanghai' ||
    value.session_required !== true ||
    value.retention_days !== 30 ||
    !oneOf(value.host_journal_binding, ['disabled', 'configured', 'unconfirmed'])
  )
    return invalid();
  evidenceClock(value.created_at, checked);
  if (value.next_run_at !== null) {
    // OS-provided next-run clocks can be future, queued or delayed; do not manufacture a new one.
    if (!['ready', 'queued'].includes(value.task_state)) return invalid();
    utc(value.next_run_at);
  }
  return { ...value } as BackupSchedulePlan;
}
function run(value: unknown, checked: bigint): BackupScheduleRun | null {
  if (value === null) return null;
  exact(value, ['id', 'started_at', 'finished_at', 'status', 'reason_code', 'backup_id']);
  if (
    !id(value.id) ||
    !oneOf(value.status, ['running', 'created', 'not_due', 'rejected', 'unconfirmed'])
  )
    return invalid();
  evidenceClock(value.started_at, checked);
  if (value.finished_at === null) {
    // An interrupted attempt has no ending receipt; do not invent a finish clock or live process.
    if (!['running', 'unconfirmed'].includes(value.status)) return invalid();
  } else {
    if (value.status === 'running' || utc(value.finished_at) < utc(value.started_at))
      return invalid();
    evidenceClock(value.finished_at, checked);
  }
  const reason =
    value.status === 'rejected'
      ? 'SCHEDULE_RUN_REJECTED'
      : value.status === 'unconfirmed'
        ? 'SCHEDULE_OUTCOME_UNCONFIRMED'
        : null;
  if (
    value.reason_code !== reason ||
    (value.status === 'created' ? !id(value.backup_id) : value.backup_id !== null)
  )
    return invalid();
  return { ...value } as BackupScheduleRun;
}
function archive(value: unknown, checked: bigint): BackupScheduleArchive | null {
  if (value === null) return null;
  exact(value, ['id', 'completed_at', 'verification']);
  if (!id(value.id) || value.verification !== 'toc_only') return invalid();
  evidenceClock(value.completed_at, checked);
  return { ...value } as BackupScheduleArchive;
}
export function parseBackupScheduleStatus(value: unknown): BackupScheduleStatus {
  exact(value, [
    'contract',
    'checked_at',
    'state',
    'reason_code',
    'plan',
    'last_run',
    'last_archive',
  ]);
  if (value.contract !== 'local-backup-schedule-status/v2') return invalid();
  const checked = utc(value.checked_at);
  if (value.state === 'available') {
    if (value.reason_code !== null) return invalid();
    return {
      contract: value.contract,
      checked_at: value.checked_at as string,
      state: value.state,
      reason_code: null,
      plan: plan(value.plan, checked),
      last_run: run(value.last_run, checked),
      last_archive: archive(value.last_archive, checked),
    };
  }
  if (value.plan !== null || value.last_run !== null || value.last_archive !== null)
    return invalid();
  if (value.state === 'unconfigured' && value.reason_code === null)
    return { ...value } as BackupScheduleStatus;
  if (
    value.state === 'unavailable' &&
    oneOf(value.reason_code, [
      'SCHEDULE_UNAVAILABLE',
      'SCHEDULE_INVALID',
      'SCHEDULE_TARGET_CHANGED',
      'SCHEDULE_UNSUPPORTED',
    ])
  )
    return { ...value } as BackupScheduleStatus;
  return invalid();
}

function strictJson(text: string): unknown {
  const value: unknown = JSON.parse(text);
  // JSON.parse drops duplicate keys. Scan the original tokens, including escaped key spellings.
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
        if (current.keys.has(key)) return invalid();
        current.keys.add(key);
        current.key = false;
      }
    } else if (token === '{' || token === '[')
      stack.push({ object: token === '{', keys: new Set(), key: token === '{' });
    else if (token === '}' || token === ']') stack.pop();
    else if (token === ',' && stack.at(-1)?.object) stack.at(-1)!.key = true;
    else if (/[0-9-]/.test(token)) {
      const number = /^[0-9eE+.-]+/.exec(text.slice(i))![0];
      if (!/^(?:0|[1-9][0-9]*)$/.test(number) || !Number.isSafeInteger(Number(number)))
        return invalid();
      i += number.length - 1;
    }
  }
  return value;
}
const LIMIT = 64 * 1024;
const checkAbort = (signal?: AbortSignal) => {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
};
async function body(response: Response, signal?: AbortSignal): Promise<unknown> {
  const length = response.headers.get('Content-Length');
  if (
    response.redirected ||
    !/^application\/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?$/i.test(
      response.headers.get('Content-Type') ?? '',
    ) ||
    !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('Cache-Control') ?? '') ||
    (length !== null && (!/^(?:0|[1-9][0-9]*)$/.test(length) || Number(length) > LIMIT))
  )
    return invalid();
  const reader = response.body?.getReader();
  if (!reader) return invalid();
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      checkAbort(signal);
      const result = await reader.read();
      checkAbort(signal);
      if (result.done) break;
      size += result.value.byteLength;
      if (size > LIMIT) {
        void reader.cancel().catch(() => {});
        return invalid();
      }
      chunks.push(result.value);
    }
  } finally {
    reader.releaseLock();
  }
  if (length !== null && size !== Number(length)) return invalid();
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return strictJson(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes));
}
export async function getBackupScheduleStatus(signal?: AbortSignal): Promise<BackupScheduleStatus> {
  checkAbort(signal);
  let response: Response;
  try {
    response = await apiFetch('/api/v1/backup-schedule', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch {
    checkAbort(signal);
    throw new BackupScheduleError('UNAVAILABLE');
  }
  checkAbort(signal);
  if (response.status !== 200)
    throw new BackupScheduleError(response.status === 403 ? 'FORBIDDEN' : 'UNAVAILABLE');
  try {
    const value = await body(response, signal);
    checkAbort(signal);
    return parseBackupScheduleStatus(value);
  } catch {
    checkAbort(signal);
    return invalid();
  }
}
