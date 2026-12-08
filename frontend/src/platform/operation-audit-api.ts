import { ApiAccessError, apiFetch } from './api-fetch';

export type OperationAuditScope = 'real' | 'fixture';
export type OperationAuditKind = 'all' | 'strategy' | 'account';
export type OperationAuditFilter = { scope: OperationAuditScope; kind: OperationAuditKind };
export const OPERATION_AUDIT_ACTIONS = [
  'strategy.create',
  'strategy.update',
  'strategy.validate',
  'strategy.publish',
  'strategy.copy',
  'strategy.instance',
  'strategy.visibility',
  'account.open',
  'account.submit',
  'account.cancel',
  'account.state',
  'account.archive',
  'account.confirm',
  'account.resume',
  'account.action',
] as const;
export type OperationAuditAction = (typeof OPERATION_AUDIT_ACTIONS)[number];
export type OperationAuditObjectKind =
  | 'draft'
  | 'release'
  | 'instance'
  | 'release_visibility'
  | 'account'
  | 'benchmark';
export type OperationAuditVersionKind =
  | 'draft_revision'
  | 'release_version'
  | 'instance_revision'
  | 'visibility_revision'
  | 'account_revision'
  | 'benchmark_revision';
export type OperationAuditVersion = {
  kind: OperationAuditVersionKind;
  object_id: string;
  value: number;
};
export type OperationAuditRecord = {
  contract: 'operation-audit-record/v1';
  id: string;
  ordinal: number;
  scope: OperationAuditScope;
  actor: {
    kind: 'authenticated_single_user' | 'unauthenticated_request' | 'local_program';
    channel: 'http' | 'local_program';
  };
  action: OperationAuditAction;
  object: { kind: OperationAuditObjectKind; id: string };
  before_version: OperationAuditVersion | null;
  after_version: OperationAuditVersion;
  reason: 'command_recorded' | 'validation_result_saved';
  occurred_at: string;
  recorded_at: string;
  result: 'recorded';
  source_ref: string;
};
export type OperationAuditPage = OperationAuditFilter & {
  contract: 'operation-audit/v1';
  checked_at: string;
  snapshot_at: string;
  expires_at: string;
  watermark: { ordinal: number; head_id: string | null };
  member_count: number;
  member_hash: string;
  items: OperationAuditRecord[];
  has_more: boolean;
  next_cursor: string | null;
  coverage: 'strategy_and_simulation_commands';
  verification: 'full_watermark_prefix';
};
export type OperationAuditErrorCode =
  | 'UNAVAILABLE'
  | 'FORBIDDEN'
  | 'WITHDRAWN'
  | 'INVALID_RESPONSE'
  | 'EXPIRED'
  | 'CONTEXT_CHANGED';
export class OperationAuditError extends Error {
  constructor(readonly code: OperationAuditErrorCode) {
    super(code);
    this.name = 'OperationAuditError';
  }
}
const invalid = () => new OperationAuditError('INVALID_RESPONSE');
const hash = (value: unknown): value is string =>
  typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
const uuid = (value: unknown): value is string =>
  typeof value === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(value);
const count = (value: unknown, minimum = 0): value is number =>
  typeof value === 'number' &&
  Number.isSafeInteger(value) &&
  value >= minimum &&
  !Object.is(value, -0);
function exact(value: unknown, keys: string[]): asserts value is Record<string, unknown> {
  if (
    typeof value !== 'object' ||
    value === null ||
    Array.isArray(value) ||
    ![Object.prototype, null].includes(Object.getPrototypeOf(value)) ||
    Object.keys(value).length !== keys.length ||
    !keys.every((key) => Object.hasOwn(value, key))
  )
    throw invalid();
}
function filter(value: OperationAuditFilter) {
  if (
    !['real', 'fixture'].includes(value.scope) ||
    !['all', 'strategy', 'account'].includes(value.kind)
  )
    throw invalid();
}

/** Normalize the source's UTC spelling without discarding microseconds. */
export function operationAuditUtc(value: unknown): { canonical: string; micros: bigint } {
  if (typeof value !== 'string') throw invalid();
  const match =
    /^(\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(
      value,
    );
  if (!match || value.startsWith('0000')) throw invalid();
  const seconds = Date.parse(`${match[1]}Z`);
  if (!Number.isFinite(seconds) || new Date(seconds).toISOString().slice(0, 19) !== match[1])
    throw invalid();
  const fraction = (match[2] ?? '').padEnd(6, '0');
  return {
    canonical: `${match[1]}.${fraction}+00:00`,
    micros: BigInt(seconds) * 1000n + BigInt(fraction),
  };
}
const VERSION_KINDS = [
  'draft_revision',
  'release_version',
  'instance_revision',
  'visibility_revision',
  'account_revision',
  'benchmark_revision',
];
function version(value: unknown): OperationAuditVersion {
  exact(value, ['kind', 'object_id', 'value']);
  if (
    !VERSION_KINDS.includes(String(value.kind)) ||
    !uuid(value.object_id) ||
    !count(
      value.value,
      ['account_revision', 'benchmark_revision'].includes(String(value.kind)) ? 0 : 1,
    )
  )
    throw invalid();
  return value as OperationAuditVersion;
}
const STRATEGY_KINDS = {
  'strategy.create': ['draft', 'draft_revision'],
  'strategy.update': ['draft', 'draft_revision'],
  'strategy.validate': ['draft', 'draft_revision'],
  'strategy.publish': ['release', 'release_version'],
  'strategy.copy': ['draft', 'draft_revision'],
  'strategy.instance': ['instance', 'instance_revision'],
  'strategy.visibility': ['release_visibility', 'visibility_revision'],
} as const;
function record(value: unknown, scope: OperationAuditScope): OperationAuditRecord {
  exact(value, [
    'contract',
    'id',
    'ordinal',
    'scope',
    'actor',
    'action',
    'object',
    'before_version',
    'after_version',
    'reason',
    'occurred_at',
    'recorded_at',
    'result',
    'source_ref',
  ]);
  exact(value.actor, ['kind', 'channel']);
  exact(value.object, ['kind', 'id']);
  const before = value.before_version === null ? null : version(value.before_version);
  const after = version(value.after_version);
  const action = value.action as OperationAuditAction;
  if (
    value.contract !== 'operation-audit-record/v1' ||
    !hash(value.id) ||
    !count(value.ordinal, 1) ||
    value.scope !== scope ||
    !OPERATION_AUDIT_ACTIONS.includes(action) ||
    !['authenticated_single_user', 'unauthenticated_request', 'local_program'].includes(
      String(value.actor.kind),
    ) ||
    !['http', 'local_program'].includes(String(value.actor.channel)) ||
    (value.actor.kind === 'local_program') !== (value.actor.channel === 'local_program') ||
    !uuid(value.object.id) ||
    value.result !== 'recorded' ||
    !hash(value.source_ref) ||
    !['command_recorded', 'validation_result_saved'].includes(String(value.reason)) ||
    (value.reason === 'validation_result_saved') !== (action === 'strategy.validate')
  )
    throw invalid();
  if (action.startsWith('account.')) {
    if (
      !['account', 'benchmark'].includes(String(value.object.kind)) ||
      after.kind !== (value.object.kind === 'account' ? 'account_revision' : 'benchmark_revision')
    )
      throw invalid();
  } else {
    const kinds = STRATEGY_KINDS[action as keyof typeof STRATEGY_KINDS];
    if (!kinds || value.object.kind !== kinds[0] || after.kind !== kinds[1]) throw invalid();
  }
  if (after.object_id !== value.object.id) throw invalid();
  if (action === 'strategy.publish' || action === 'strategy.copy') {
    if (
      !before ||
      before.kind !== (action === 'strategy.publish' ? 'draft_revision' : 'release_version')
    )
      throw invalid();
  } else if (before !== null) throw invalid();
  if (
    (['strategy.create', 'strategy.copy'].includes(action) && after.value !== 1) ||
    (action === 'account.open' && after.value !== 0)
  )
    throw invalid();
  // Business, database capture and application reading clocks are distinct.
  return {
    ...value,
    occurred_at: operationAuditUtc(value.occurred_at).canonical,
    recorded_at: operationAuditUtc(value.recorded_at).canonical,
  } as OperationAuditRecord;
}
function canonical(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
  return (
    '{' +
    Object.keys(value)
      .sort()
      .map((key) => JSON.stringify(key) + ':' + canonical((value as Record<string, unknown>)[key]))
      .join(',') +
    '}'
  );
}
async function digest(value: unknown) {
  try {
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(canonical(value)));
    return Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, '0')).join('');
  } catch {
    throw invalid();
  }
}

export async function parseOperationAuditPage(
  value: unknown,
  requested: OperationAuditFilter,
  previous?: OperationAuditPage,
): Promise<OperationAuditPage> {
  filter(requested);
  exact(value, [
    'contract',
    'scope',
    'kind',
    'checked_at',
    'snapshot_at',
    'expires_at',
    'watermark',
    'member_count',
    'member_hash',
    'items',
    'has_more',
    'next_cursor',
    'coverage',
    'verification',
  ]);
  exact(value.watermark, ['ordinal', 'head_id']);
  const checked = operationAuditUtc(value.checked_at),
    snapshot = operationAuditUtc(value.snapshot_at),
    expires = operationAuditUtc(value.expires_at);
  if (
    value.contract !== 'operation-audit/v1' ||
    value.scope !== requested.scope ||
    value.kind !== requested.kind ||
    value.coverage !== 'strategy_and_simulation_commands' ||
    value.verification !== 'full_watermark_prefix' ||
    !count(value.watermark.ordinal) ||
    !(value.watermark.head_id === null || hash(value.watermark.head_id)) ||
    (value.watermark.ordinal === 0) !== (value.watermark.head_id === null) ||
    !count(value.member_count) ||
    (value.member_count === 0) !== (value.watermark.ordinal === 0) ||
    value.member_count > value.watermark.ordinal ||
    !hash(value.member_hash) ||
    snapshot.micros > checked.micros ||
    checked.micros >= expires.micros ||
    expires.micros - snapshot.micros !== 900_000_000n ||
    !Array.isArray(value.items) ||
    value.items.length > 20 ||
    value.items.length > value.member_count ||
    typeof value.has_more !== 'boolean' ||
    !(
      value.next_cursor === null ||
      (typeof value.next_cursor === 'string' && /^[A-Za-z0-9_-]{1,2048}$/.test(value.next_cursor))
    ) ||
    value.has_more !== (value.next_cursor !== null)
  )
    throw invalid();
  const items = value.items.map((item) => record(item, requested.scope));
  const first = items[0];
  for (let index = 0; index < items.length; index++) {
    const item = items[index];
    if (
      item.ordinal > value.watermark.ordinal ||
      (index > 0 && item.ordinal >= items[index - 1].ordinal) ||
      (requested.kind !== 'all' && !item.action.startsWith(requested.kind + '.')) ||
      (item.ordinal === value.watermark.ordinal && item.id !== value.watermark.head_id)
    )
      throw invalid();
    const { id, ...payload } = item;
    if ((await digest(payload)) !== id) throw invalid();
  }
  if (
    new Set(items.map((item) => item.id)).size !== items.length ||
    (value.has_more && (items.length !== 20 || value.member_count <= 20))
  )
    throw invalid();
  if (previous) {
    if (
      !previous.has_more ||
      !first ||
      previous.scope !== requested.scope ||
      previous.kind !== requested.kind ||
      value.watermark.ordinal !== previous.watermark.ordinal ||
      value.watermark.head_id !== previous.watermark.head_id ||
      value.member_count !== previous.member_count ||
      value.member_hash !== previous.member_hash ||
      snapshot.canonical !== previous.snapshot_at ||
      expires.canonical !== previous.expires_at ||
      first.ordinal >= previous.items.at(-1)!.ordinal ||
      value.next_cursor === previous.next_cursor
    )
      throw invalid();
  } else if (
    requested.kind === 'all' &&
    (first
      ? first.ordinal !== value.watermark.ordinal || first.id !== value.watermark.head_id
      : value.member_count !== 0)
  )
    throw invalid();
  const page = {
    ...value,
    checked_at: checked.canonical,
    snapshot_at: snapshot.canonical,
    expires_at: expires.canonical,
    items,
  } as OperationAuditPage;
  if (!previous) await validateOperationAuditPages([page]);
  return page;
}

/** Recheck the accumulated public prefix; gaps are allocation gaps, never missing rows. */
export async function validateOperationAuditPages(pages: readonly OperationAuditPage[]) {
  if (!pages.length) throw invalid();
  const first = pages[0],
    last = pages.at(-1)!;
  for (const [index, page] of pages.entries()) {
    if (
      page.scope !== first.scope ||
      page.kind !== first.kind ||
      page.snapshot_at !== first.snapshot_at ||
      page.expires_at !== first.expires_at ||
      page.watermark.ordinal !== first.watermark.ordinal ||
      page.watermark.head_id !== first.watermark.head_id ||
      page.member_count !== first.member_count ||
      page.member_hash !== first.member_hash ||
      (index > 0 && !pages[index - 1].has_more)
    )
      throw invalid();
  }
  const items = pages.flatMap((page) => page.items);
  if (
    items.length > first.member_count ||
    new Set(items.map((item) => item.id)).size !== items.length ||
    items.some((item, index) => index > 0 && item.ordinal >= items[index - 1].ordinal) ||
    (last.has_more && items.length >= first.member_count)
  )
    throw invalid();
  if (first.kind === 'all' && !last.has_more) {
    if (
      items.length !== first.member_count ||
      (await digest({
        contract: 'operation-audit-members/v1',
        scope: first.scope,
        watermark: first.watermark,
        members: [...items].reverse().map((item) => ({ ordinal: item.ordinal, id: item.id })),
      })) !== first.member_hash
    )
      throw invalid();
  }
}
function strictJson(text: string): unknown {
  const value: unknown = JSON.parse(text);
  const stack: { object: boolean; keys: Set<string>; key: boolean }[] = [];
  for (let index = 0; index < text.length; index++) {
    const token = text[index];
    if (token === '"') {
      const start = index++;
      for (; index < text.length; index++) {
        if (text[index] === '\\') index++;
        else if (text[index] === '"') break;
      }
      const current = stack.at(-1);
      if (current?.object && current.key) {
        const key = JSON.parse(text.slice(start, index + 1)) as string;
        if (current.keys.has(key)) throw invalid();
        current.keys.add(key);
        current.key = false;
      }
    } else if (token === '{' || token === '[')
      stack.push({ object: token === '{', keys: new Set(), key: token === '{' });
    else if (token === '}' || token === ']') stack.pop();
    else if (token === ',' && stack.at(-1)?.object) stack.at(-1)!.key = true;
    else if (/[0-9-]/.test(token)) {
      const number = /^[0-9eE+.-]+/.exec(text.slice(index))![0];
      if (!/^(?:0|[1-9][0-9]*)$/.test(number) || !Number.isSafeInteger(Number(number)))
        throw invalid();
      index += number.length - 1;
    }
  }
  return value;
}
const checkAbort = (signal?: AbortSignal) => {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
};
export async function getOperationAuditPage(
  requested: OperationAuditFilter,
  signal?: AbortSignal,
  previous?: OperationAuditPage,
): Promise<{ page: OperationAuditPage; deadline: number }> {
  filter(requested);
  checkAbort(signal);
  if (
    previous &&
    (!previous.has_more ||
      !previous.next_cursor ||
      !/^[A-Za-z0-9_-]{1,2048}$/.test(previous.next_cursor) ||
      previous.scope !== requested.scope ||
      previous.kind !== requested.kind)
  )
    throw invalid();
  const started = performance.now();
  const params = new URLSearchParams({ scope: requested.scope, kind: requested.kind, limit: '20' });
  if (previous) params.set('cursor', previous.next_cursor!);
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/system/operation-audit?${params}`, {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch (error) {
    checkAbort(signal);
    throw new OperationAuditError(error instanceof ApiAccessError ? 'WITHDRAWN' : 'UNAVAILABLE');
  }
  checkAbort(signal);
  if (response.status === 403) throw new OperationAuditError('FORBIDDEN');
  if (response.status === 404 || response.status === 401)
    throw new OperationAuditError('WITHDRAWN');
  if ([400, 409, 410, 422].includes(response.status))
    throw new OperationAuditError('CONTEXT_CHANGED');
  if (response.status !== 200) throw new OperationAuditError('UNAVAILABLE');
  const length = response.headers.get('content-length');
  if (
    response.redirected ||
    (length !== null && (!/^(?:0|[1-9][0-9]*)$/.test(length) || Number(length) > 131072)) ||
    !/^application\/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?$/i.test(
      response.headers.get('content-type') ?? '',
    ) ||
    !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '') ||
    response.headers.get('x-content-type-options')?.toLowerCase() !== 'nosniff'
  )
    throw invalid();
  let page: OperationAuditPage;
  try {
    const raw = await response.text();
    checkAbort(signal);
    if (new TextEncoder().encode(raw).length > 131072) throw invalid();
    page = await parseOperationAuditPage(strictJson(raw), requested, previous);
    checkAbort(signal);
  } catch (error) {
    checkAbort(signal);
    if (error instanceof ApiAccessError) throw new OperationAuditError('WITHDRAWN');
    throw invalid();
  }
  const deadline =
    started +
    Number(operationAuditUtc(page.expires_at).micros - operationAuditUtc(page.checked_at).micros) /
      1000;
  if (performance.now() >= deadline) throw new OperationAuditError('EXPIRED');
  return { page, deadline };
}
