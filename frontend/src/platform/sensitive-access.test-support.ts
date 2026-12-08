/** Synthetic closed records only; never actual authentication, PG or browser evidence. */
import { createHash, webcrypto } from 'node:crypto';
import type {
  AccessAuditAction,
  AccessAuditEvent,
  AccessAuditPage,
  AccessAuditRecord,
} from './sensitive-access-api';
export { webcrypto as accessAuditCrypto };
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
export const accessHash = (value: unknown) =>
  createHash('sha256').update(canonical(value)).digest('hex');
export function sealAccessRecord(value: AccessAuditRecord): AccessAuditRecord {
  const payload = { ...value } as Omit<AccessAuditRecord, 'id'> & { id?: string };
  delete payload.id;
  return { ...value, id: accessHash(payload) };
}
export function accessRecord(
  ordinal = 1000,
  updates: Partial<AccessAuditEvent> = {},
): AccessAuditRecord {
  return sealAccessRecord({
    contract: 'sensitive-access-record/v1',
    id: '',
    ordinal,
    event: {
      contract: 'sensitive-access-event/v1',
      occurrence_id: ordinal.toString(16).padStart(32, '0'),
      source_kind: 'server_access_decision',
      actor: { kind: 'authenticated_single_user', channel: 'http' },
      action: 'access.login',
      object: { kind: 'api_instance', id: '00000000-0000-4000-8000-000000000001' },
      before_version: null,
      after_version: null,
      outcome: 'session_created',
      reason: 'ACCESS_SESSION_CREATED',
      occurred_at: '2026-10-27T04:00:01.000003+00:00',
      context: {
        schema_revision: '0050_sensitive_access',
        source_fingerprint: 'a'.repeat(64),
        access_policy_fingerprint: 'b'.repeat(64),
      },
      ...updates,
    },
    recorded_at: '2026-10-27T03:59:59.000001+00:00',
  });
}
export function accessRecords(total = 22) {
  return Array.from({ length: total }, (_, index) =>
    accessRecord(
      1000 - index * 3,
      index % 2
        ? {
            action: 'access.logout',
            outcome: 'logout_processed',
            reason: 'ACCESS_LOGOUT_PROCESSED',
          }
        : {},
    ),
  );
}
export function accessPage(
  total = 22,
  offset = 0,
  action: AccessAuditAction = 'all',
  records = accessRecords(total),
): AccessAuditPage {
  const selected = records.filter(
    (row) => action === 'all' || row.event.action === 'access.' + action,
  );
  const items = selected.slice(offset, offset + 20),
    more = selected.length > offset + items.length;
  const watermark = { ordinal: records[0]?.ordinal ?? 0, head_id: records[0]?.id ?? null };
  return {
    contract: 'sensitive-access/v1',
    scope: 'application',
    action,
    checked_at: offset ? '2026-10-27T04:00:01.123456+00:00' : '2026-10-27T04:00:00.123456+00:00',
    snapshot_at: '2026-10-27T04:00:00.123456+00:00',
    expires_at: '2026-10-27T04:15:00.123456+00:00',
    watermark,
    member_count: records.length,
    member_hash: accessHash({
      contract: 'sensitive-access-members/v1',
      scope: 'application',
      watermark,
      members: [...records].reverse().map(({ ordinal, id }) => ({ ordinal, id })),
    }),
    items,
    has_more: more,
    next_cursor: more ? `closed_access_${action}_${offset + 20}` : null,
    coverage: 'server_login_logout_decisions',
    verification: 'full_watermark_prefix',
  };
}
export function accessResponse(value: unknown = accessPage(), status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: {
      'Content-Type': 'application/json',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
    },
  });
}
export function pendingAccessResponse() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((accept) => {
    resolve = accept;
  });
  return { resolve, promise };
}
