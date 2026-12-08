import { apiFetch } from './api-fetch';
export type SecurityAuditReason =
  | 'WRITE_HOST_REJECTED'
  | 'CROSS_SITE_WRITE_REJECTED'
  | 'WRITE_ORIGIN_REJECTED';

export type SecurityAuditRecord = {
  contract: 'platform-security-audit-record/v1';
  id: string;
  ordinal: number;
  previous_id: string | null;
  event: {
    contract: 'platform-security-audit-event/v1';
    occurrence_id: string;
    actor: 'unidentified_request';
    action: 'write_rejected';
    object_kind: 'local_write_boundary';
    object_id: null;
    before_version: null;
    after_version: null;
    reason: SecurityAuditReason;
    occurred_at: string;
  };
  recorded_at: string;
};

export type SecurityAuditPage = {
  contract: 'platform-security-audit-page/v1';
  checked_at: string;
  snapshot_at: string;
  expires_at: string;
  watermark: { ordinal: number; head_id: string | null };
  items: SecurityAuditRecord[];
  has_more: boolean;
  next_cursor: string | null;
  verification: 'page_and_anchor';
};

export type SecurityAuditErrorCode = 'UNAVAILABLE' | 'FORBIDDEN' | 'INVALID_RESPONSE' | 'EXPIRED';
export class SecurityAuditError extends Error {
  constructor(readonly code: SecurityAuditErrorCode) {
    super(code);
    this.name = 'SecurityAuditError';
  }
}

const invalid = () => new SecurityAuditError('INVALID_RESPONSE');
const hex = (value: unknown, length: number): value is string =>
  typeof value === 'string' && value.length === length && /^[0-9a-f]+$/.test(value);
const ordinal = (value: unknown, minimum: number): value is number =>
  typeof value === 'number' &&
  Number.isSafeInteger(value) &&
  value >= minimum &&
  !Object.is(value, -0);
function exact(value: unknown, keys: string[]): asserts value is Record<string, unknown> {
  if (
    typeof value !== 'object' ||
    value === null ||
    Array.isArray(value) ||
    Object.keys(value).length !== keys.length ||
    !keys.every((key) => Object.hasOwn(value, key))
  )
    throw invalid();
}

// Validate calendar seconds with Date, but retain/compare all six microsecond digits as integers.
export function securityAuditUtc(value: unknown): { canonical: string; micros: bigint } {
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
    canonical: `${match[1]}${Number(fraction) ? `.${fraction}` : ''}+00:00`,
    micros: BigInt(seconds) * 1000n + BigInt(fraction),
  };
}

function record(value: unknown, snapshot: bigint): SecurityAuditRecord {
  exact(value, ['contract', 'id', 'ordinal', 'previous_id', 'event', 'recorded_at']);
  exact(value.event, [
    'contract',
    'occurrence_id',
    'actor',
    'action',
    'object_kind',
    'object_id',
    'before_version',
    'after_version',
    'reason',
    'occurred_at',
  ]);
  const event = value.event;
  const occurred = securityAuditUtc(event.occurred_at);
  const recorded = securityAuditUtc(value.recorded_at);
  if (
    value.contract !== 'platform-security-audit-record/v1' ||
    !hex(value.id, 64) ||
    !ordinal(value.ordinal, 1) ||
    !(value.previous_id === null || hex(value.previous_id, 64)) ||
    (value.ordinal === 1) !== (value.previous_id === null) ||
    event.contract !== 'platform-security-audit-event/v1' ||
    !hex(event.occurrence_id, 32) ||
    event.actor !== 'unidentified_request' ||
    event.action !== 'write_rejected' ||
    event.object_kind !== 'local_write_boundary' ||
    event.object_id !== null ||
    event.before_version !== null ||
    event.after_version !== null ||
    typeof event.reason !== 'string' ||
    !['WRITE_HOST_REJECTED', 'CROSS_SITE_WRITE_REJECTED', 'WRITE_ORIGIN_REJECTED'].includes(
      event.reason,
    ) ||
    occurred.micros > recorded.micros ||
    recorded.micros > snapshot
  )
    throw invalid();
  return {
    ...value,
    recorded_at: recorded.canonical,
    event: { ...event, occurred_at: occurred.canonical },
  } as SecurityAuditRecord;
}

export function parseSecurityAuditPage(
  value: unknown,
  previous?: SecurityAuditPage,
): SecurityAuditPage {
  exact(value, [
    'contract',
    'checked_at',
    'snapshot_at',
    'expires_at',
    'watermark',
    'items',
    'has_more',
    'next_cursor',
    'verification',
  ]);
  exact(value.watermark, ['ordinal', 'head_id']);
  const checked = securityAuditUtc(value.checked_at);
  const snapshot = securityAuditUtc(value.snapshot_at);
  const expires = securityAuditUtc(value.expires_at);
  if (
    value.contract !== 'platform-security-audit-page/v1' ||
    value.verification !== 'page_and_anchor' ||
    !ordinal(value.watermark.ordinal, 0) ||
    !(value.watermark.head_id === null || hex(value.watermark.head_id, 64)) ||
    (value.watermark.ordinal === 0) !== (value.watermark.head_id === null) ||
    snapshot.micros > checked.micros ||
    checked.micros >= expires.micros ||
    expires.micros - snapshot.micros !== 900_000_000n ||
    !Array.isArray(value.items) ||
    value.items.length > 20 ||
    typeof value.has_more !== 'boolean' ||
    !(
      value.next_cursor === null ||
      (typeof value.next_cursor === 'string' && /^[A-Za-z0-9_-]{1,2048}$/.test(value.next_cursor))
    ) ||
    value.has_more !== (value.next_cursor !== null)
  )
    throw invalid();
  const items = value.items.map((item) => record(item, snapshot.micros));
  for (let index = 1; index < items.length; index++) {
    if (
      items[index].ordinal !== items[index - 1].ordinal - 1 ||
      items[index].id !== items[index - 1].previous_id ||
      securityAuditUtc(items[index].recorded_at).micros >
        securityAuditUtc(items[index - 1].recorded_at).micros
    )
      throw invalid();
  }
  if (
    new Set(items.map((item) => item.id)).size !== items.length ||
    new Set(items.map((item) => item.event.occurrence_id)).size !== items.length
  )
    throw invalid();
  const first = items[0];
  const last = items.at(-1);
  if (previous) {
    const previousLast = previous.items.at(-1);
    if (
      !previous.has_more ||
      !previousLast ||
      !first ||
      value.watermark.ordinal !== previous.watermark.ordinal ||
      value.watermark.head_id !== previous.watermark.head_id ||
      snapshot.canonical !== previous.snapshot_at ||
      expires.canonical !== previous.expires_at ||
      checked.micros < securityAuditUtc(previous.checked_at).micros ||
      first.id !== previousLast.previous_id ||
      first.ordinal !== previousLast.ordinal - 1 ||
      securityAuditUtc(first.recorded_at).micros > securityAuditUtc(previousLast.recorded_at).micros
    )
      throw invalid();
  } else if (
    first
      ? first.ordinal !== value.watermark.ordinal || first.id !== value.watermark.head_id
      : value.watermark.ordinal !== 0
  ) {
    throw invalid();
  }
  if (
    value.has_more
      ? items.length !== 20 || !last || last.ordinal <= 1
      : last
        ? last.ordinal !== 1 || last.previous_id !== null
        : value.watermark.ordinal !== 0
  )
    throw invalid();
  return {
    ...value,
    checked_at: checked.canonical,
    snapshot_at: snapshot.canonical,
    expires_at: expires.canonical,
    items,
  } as SecurityAuditPage;
}

export type SecurityAuditReceived = { page: SecurityAuditPage; deadline: number };
const checkAbort = (signal?: AbortSignal) => {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
};

export async function getSecurityAuditPage(
  signal?: AbortSignal,
  previous?: SecurityAuditPage,
): Promise<SecurityAuditReceived> {
  checkAbort(signal);
  if (
    previous &&
    (!previous.has_more ||
      !previous.next_cursor ||
      !/^[A-Za-z0-9_-]{1,2048}$/.test(previous.next_cursor))
  )
    throw invalid();
  const started = performance.now();
  const params = new URLSearchParams({ limit: '20' });
  if (previous) params.set('cursor', previous.next_cursor!);
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/system/security-audit?${params}`, {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch {
    checkAbort(signal);
    throw new SecurityAuditError('UNAVAILABLE');
  }
  checkAbort(signal);
  if (response.status === 403) throw new SecurityAuditError('FORBIDDEN');
  if ([400, 409, 410].includes(response.status)) throw new SecurityAuditError('EXPIRED');
  if (response.status !== 200) throw new SecurityAuditError('UNAVAILABLE');
  if (
    response.redirected ||
    !/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') ?? '') ||
    !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '')
  )
    throw invalid();
  let page: SecurityAuditPage;
  try {
    const body = await response.text();
    checkAbort(signal);
    if (new TextEncoder().encode(body).length > 131072) throw invalid();
    page = parseSecurityAuditPage(JSON.parse(body), previous);
  } catch {
    checkAbort(signal);
    throw invalid();
  }
  const remaining =
    Number(securityAuditUtc(page.expires_at).micros - securityAuditUtc(page.checked_at).micros) /
    1000;
  const deadline = started + remaining;
  if (performance.now() >= deadline) throw new SecurityAuditError('EXPIRED');
  return { page, deadline };
}
