import { ApiAccessError, apiFetch } from './api-fetch';

export type AccessAuditAction = 'all' | 'login' | 'logout';
export const ACCESS_AUDIT_REASONS = [
  'ACCESS_SESSION_CREATED',
  'ACCESS_LOGOUT_PROCESSED',
  'ACCESS_LOGIN_UNAVAILABLE',
  'ACCESS_RUNTIME_UNAVAILABLE',
  'ACCESS_DISABLED',
  'ACCESS_REQUEST_REJECTED',
  'ACCESS_REQUEST_TIMED_OUT',
  'ACCESS_ORIGIN_REJECTED',
  'ACCESS_AUTHENTICATION_REQUIRED',
  'ACCESS_LOGIN_REJECTED',
  'ACCESS_LOGIN_THROTTLED',
  'ACCESS_CSRF_REJECTED',
] as const;
export type AccessAuditEvent = {
  contract: 'sensitive-access-event/v1';
  occurrence_id: string;
  source_kind: 'server_access_decision';
  actor: { kind: 'authenticated_single_user' | 'unauthenticated_request'; channel: 'http' };
  action: 'access.login' | 'access.logout';
  object: { kind: 'api_instance'; id: string };
  before_version: null;
  after_version: null;
  outcome: 'session_created' | 'logout_processed' | 'rejected' | 'unavailable';
  reason: (typeof ACCESS_AUDIT_REASONS)[number];
  occurred_at: string;
  context: {
    schema_revision: string;
    source_fingerprint: string;
    access_policy_fingerprint: string;
  };
};
export type AccessAuditRecord = {
  contract: 'sensitive-access-record/v1';
  id: string;
  ordinal: number;
  event: AccessAuditEvent;
  recorded_at: string;
};
export type AccessAuditPage = {
  contract: 'sensitive-access/v1';
  scope: 'application';
  action: AccessAuditAction;
  checked_at: string;
  snapshot_at: string;
  expires_at: string;
  watermark: { ordinal: number; head_id: string | null };
  member_count: number;
  member_hash: string;
  items: AccessAuditRecord[];
  has_more: boolean;
  next_cursor: string | null;
  coverage: 'server_login_logout_decisions';
  verification: 'full_watermark_prefix';
};
export type AccessAuditErrorCode =
  | 'UNAVAILABLE'
  | 'WITHDRAWN'
  | 'INVALID_RESPONSE'
  | 'EXPIRED'
  | 'CONTEXT_CHANGED';
export class AccessAuditError extends Error {
  constructor(readonly code: AccessAuditErrorCode) {
    super(code);
    this.name = 'AccessAuditError';
  }
}
const invalid = () => new AccessAuditError('INVALID_RESPONSE');
const hash = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const count = (v: unknown, min = 0): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= min && !Object.is(v, -0);
function exact(v: unknown, keys: string[]): asserts v is Record<string, unknown> {
  if (
    !v ||
    typeof v !== 'object' ||
    Array.isArray(v) ||
    ![Object.prototype, null].includes(Object.getPrototypeOf(v)) ||
    Object.keys(v).length !== keys.length ||
    !keys.every((key) => Object.hasOwn(v, key))
  )
    throw invalid();
}
export function accessAuditUtc(v: unknown): { canonical: string; micros: bigint } {
  if (typeof v !== 'string') throw invalid();
  const match =
    /^(\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(v);
  if (!match || v.startsWith('0000')) throw invalid();
  const seconds = Date.parse(match[1] + 'Z');
  if (!Number.isFinite(seconds) || new Date(seconds).toISOString().slice(0, 19) !== match[1])
    throw invalid();
  const fraction = (match[2] ?? '').padEnd(6, '0');
  return {
    canonical: `${match[1]}.${fraction}+00:00`,
    micros: BigInt(seconds) * 1000n + BigInt(fraction),
  };
}
function canonical(v: unknown): string {
  if (v === null || typeof v !== 'object') return JSON.stringify(v);
  if (Array.isArray(v)) return '[' + v.map(canonical).join(',') + ']';
  return (
    '{' +
    Object.keys(v)
      .sort()
      .map((key) => JSON.stringify(key) + ':' + canonical((v as Record<string, unknown>)[key]))
      .join(',') +
    '}'
  );
}
async function digest(v: unknown) {
  try {
    return Array.from(
      new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(canonical(v)))),
      (byte) => byte.toString(16).padStart(2, '0'),
    ).join('');
  } catch {
    throw invalid();
  }
}
function record(v: unknown): AccessAuditRecord {
  exact(v, ['contract', 'id', 'ordinal', 'event', 'recorded_at']);
  exact(v.event, [
    'contract',
    'occurrence_id',
    'source_kind',
    'actor',
    'action',
    'object',
    'before_version',
    'after_version',
    'outcome',
    'reason',
    'occurred_at',
    'context',
  ]);
  const e = v.event;
  exact(e.actor, ['kind', 'channel']);
  exact(e.object, ['kind', 'id']);
  exact(e.context, ['schema_revision', 'source_fingerprint', 'access_policy_fingerprint']);
  if (
    v.contract !== 'sensitive-access-record/v1' ||
    !hash(v.id) ||
    !count(v.ordinal, 1) ||
    e.contract !== 'sensitive-access-event/v1' ||
    e.source_kind !== 'server_access_decision' ||
    typeof e.occurrence_id !== 'string' ||
    !/^[0-9a-f]{32}$/.test(e.occurrence_id) ||
    typeof e.action !== 'string' ||
    !['access.login', 'access.logout'].includes(e.action) ||
    e.actor.channel !== 'http' ||
    e.object.kind !== 'api_instance' ||
    typeof e.object.id !== 'string' ||
    !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(e.object.id) ||
    e.before_version !== null ||
    e.after_version !== null ||
    typeof e.context.schema_revision !== 'string' ||
    e.context.schema_revision.length > 128 ||
    !/^[0-9]{4}_[a-z][a-z0-9_]*$/.test(e.context.schema_revision) ||
    !hash(e.context.source_fingerprint) ||
    !hash(e.context.access_policy_fingerprint) ||
    !ACCESS_AUDIT_REASONS.includes(e.reason as AccessAuditEvent['reason'])
  )
    throw invalid();
  const successful = e.outcome === 'session_created' || e.outcome === 'logout_processed';
  if (e.actor.kind !== (successful ? 'authenticated_single_user' : 'unauthenticated_request'))
    throw invalid();
  if (e.outcome === 'session_created') {
    if (e.action !== 'access.login' || e.reason !== 'ACCESS_SESSION_CREATED') throw invalid();
  } else if (e.outcome === 'logout_processed') {
    if (e.action !== 'access.logout' || e.reason !== 'ACCESS_LOGOUT_PROCESSED') throw invalid();
  } else if (e.outcome === 'unavailable') {
    if (
      e.reason !== 'ACCESS_RUNTIME_UNAVAILABLE' &&
      !(e.action === 'access.login' && e.reason === 'ACCESS_LOGIN_UNAVAILABLE')
    )
      throw invalid();
  } else if (e.outcome === 'rejected') {
    if (
      ![
        'ACCESS_DISABLED',
        'ACCESS_REQUEST_REJECTED',
        'ACCESS_REQUEST_TIMED_OUT',
        'ACCESS_ORIGIN_REJECTED',
        'ACCESS_AUTHENTICATION_REQUIRED',
        ...(e.action === 'access.login'
          ? ['ACCESS_LOGIN_REJECTED', 'ACCESS_LOGIN_THROTTLED']
          : ['ACCESS_CSRF_REJECTED']),
      ].includes(String(e.reason))
    )
      throw invalid();
  } else throw invalid();
  // Source decision, PG capture and reading TTL clocks are deliberately independent.
  return {
    ...v,
    event: { ...e, occurred_at: accessAuditUtc(e.occurred_at).canonical },
    recorded_at: accessAuditUtc(v.recorded_at).canonical,
  } as AccessAuditRecord;
}
const actionFilter = (action: AccessAuditAction) => {
  if (!['all', 'login', 'logout'].includes(action)) throw invalid();
};
export async function parseAccessAuditPage(
  v: unknown,
  action: AccessAuditAction,
  previous?: AccessAuditPage,
): Promise<AccessAuditPage> {
  actionFilter(action);
  exact(v, [
    'contract',
    'scope',
    'action',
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
  exact(v.watermark, ['ordinal', 'head_id']);
  const checked = accessAuditUtc(v.checked_at),
    snapshot = accessAuditUtc(v.snapshot_at),
    expires = accessAuditUtc(v.expires_at);
  if (
    v.contract !== 'sensitive-access/v1' ||
    v.scope !== 'application' ||
    v.action !== action ||
    v.coverage !== 'server_login_logout_decisions' ||
    v.verification !== 'full_watermark_prefix' ||
    !count(v.watermark.ordinal) ||
    !(v.watermark.head_id === null || hash(v.watermark.head_id)) ||
    (v.watermark.ordinal === 0) !== (v.watermark.head_id === null) ||
    !count(v.member_count) ||
    (v.member_count === 0) !== (v.watermark.ordinal === 0) ||
    v.member_count > v.watermark.ordinal ||
    !hash(v.member_hash) ||
    snapshot.micros > checked.micros ||
    checked.micros >= expires.micros ||
    expires.micros - snapshot.micros !== 900000000n ||
    !Array.isArray(v.items) ||
    v.items.length > 20 ||
    v.items.length > v.member_count ||
    typeof v.has_more !== 'boolean' ||
    !(
      v.next_cursor === null ||
      (typeof v.next_cursor === 'string' && /^[A-Za-z0-9_-]{1,2048}$/.test(v.next_cursor))
    ) ||
    v.has_more !== (v.next_cursor !== null)
  )
    throw invalid();
  const items = v.items.map(record),
    first = items[0];
  for (const [index, item] of items.entries()) {
    if (
      item.ordinal > v.watermark.ordinal ||
      (index > 0 && item.ordinal >= items[index - 1].ordinal) ||
      (action !== 'all' && item.event.action !== 'access.' + action) ||
      (item.ordinal === v.watermark.ordinal && item.id !== v.watermark.head_id)
    )
      throw invalid();
    const { id, ...payload } = item;
    if ((await digest(payload)) !== id) throw invalid();
  }
  if (
    new Set(items.map((item) => item.id)).size !== items.length ||
    new Set(items.map((item) => item.event.occurrence_id)).size !== items.length ||
    (v.has_more && (items.length !== 20 || v.member_count <= 20))
  )
    throw invalid();
  if (previous) {
    if (
      !previous.has_more ||
      !first ||
      previous.action !== action ||
      v.watermark.ordinal !== previous.watermark.ordinal ||
      v.watermark.head_id !== previous.watermark.head_id ||
      v.member_count !== previous.member_count ||
      v.member_hash !== previous.member_hash ||
      snapshot.canonical !== previous.snapshot_at ||
      expires.canonical !== previous.expires_at ||
      first.ordinal >= previous.items.at(-1)!.ordinal ||
      v.next_cursor === previous.next_cursor
    )
      throw invalid();
  } else if (
    action === 'all' &&
    (first
      ? first.ordinal !== v.watermark.ordinal || first.id !== v.watermark.head_id
      : v.member_count !== 0)
  )
    throw invalid();
  const page = {
    ...v,
    checked_at: checked.canonical,
    snapshot_at: snapshot.canonical,
    expires_at: expires.canonical,
    items,
  } as AccessAuditPage;
  if (!previous) await validateAccessAuditPages([page]);
  return page;
}
export async function validateAccessAuditPages(pages: readonly AccessAuditPage[]) {
  if (!pages.length) throw invalid();
  const first = pages[0],
    last = pages.at(-1)!;
  for (const [index, page] of pages.entries())
    if (
      page.action !== first.action ||
      page.snapshot_at !== first.snapshot_at ||
      page.expires_at !== first.expires_at ||
      page.watermark.ordinal !== first.watermark.ordinal ||
      page.watermark.head_id !== first.watermark.head_id ||
      page.member_count !== first.member_count ||
      page.member_hash !== first.member_hash ||
      (index > 0 && !pages[index - 1].has_more)
    )
      throw invalid();
  const items = pages.flatMap((page) => page.items);
  if (
    items.length > first.member_count ||
    new Set(items.map((item) => item.id)).size !== items.length ||
    new Set(items.map((item) => item.event.occurrence_id)).size !== items.length ||
    items.some((item, index) => index > 0 && item.ordinal >= items[index - 1].ordinal) ||
    (last.has_more && items.length >= first.member_count)
  )
    throw invalid();
  if (
    first.action === 'all' &&
    !last.has_more &&
    (items.length !== first.member_count ||
      (await digest({
        contract: 'sensitive-access-members/v1',
        scope: 'application',
        watermark: first.watermark,
        members: [...items].reverse().map((item) => ({ ordinal: item.ordinal, id: item.id })),
      })) !== first.member_hash)
  )
    throw invalid();
}
function strictJson(text: string): unknown {
  const value: unknown = JSON.parse(text),
    stack: { object: boolean; keys: Set<string>; key: boolean }[] = [];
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
const aborted = (signal?: AbortSignal) => {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
};
export async function getAccessAuditPage(
  action: AccessAuditAction,
  signal?: AbortSignal,
  previous?: AccessAuditPage,
): Promise<{ page: AccessAuditPage; deadline: number }> {
  actionFilter(action);
  aborted(signal);
  if (
    previous &&
    (!previous.has_more ||
      !previous.next_cursor ||
      !/^[A-Za-z0-9_-]{1,2048}$/.test(previous.next_cursor) ||
      previous.action !== action)
  )
    throw invalid();
  const started = performance.now(),
    params = new URLSearchParams({ action, limit: '20' });
  if (previous) params.set('cursor', previous.next_cursor!);
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/system/access-audit?${params}`, {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch (error) {
    aborted(signal);
    throw new AccessAuditError(error instanceof ApiAccessError ? 'WITHDRAWN' : 'UNAVAILABLE');
  }
  aborted(signal);
  if ([401, 403, 404].includes(response.status)) throw new AccessAuditError('WITHDRAWN');
  if ([400, 409, 410, 422].includes(response.status)) throw new AccessAuditError('CONTEXT_CHANGED');
  if (response.status !== 200) throw new AccessAuditError('UNAVAILABLE');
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
  let page: AccessAuditPage;
  try {
    const raw = await response.text();
    aborted(signal);
    if (new TextEncoder().encode(raw).length > 131072) throw invalid();
    page = await parseAccessAuditPage(strictJson(raw), action, previous);
    aborted(signal);
  } catch (error) {
    aborted(signal);
    if (error instanceof ApiAccessError) throw new AccessAuditError('WITHDRAWN');
    throw invalid();
  }
  const deadline =
    started +
    Number(accessAuditUtc(page.expires_at).micros - accessAuditUtc(page.checked_at).micros) / 1000;
  if (performance.now() >= deadline) throw new AccessAuditError('EXPIRED');
  return { page, deadline };
}
