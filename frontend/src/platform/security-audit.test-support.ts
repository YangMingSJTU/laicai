import type { SecurityAuditPage, SecurityAuditRecord } from './security-audit-api';

// Synthetic closed-contract fixtures, not captured service/source evidence.
export const auditId = (ordinal: number) => ordinal.toString(16).padStart(64, '0');
export function auditRecord(ordinal: number): SecurityAuditRecord {
  return {
    contract: 'platform-security-audit-record/v1',
    id: auditId(ordinal),
    ordinal,
    previous_id: ordinal === 1 ? null : auditId(ordinal - 1),
    event: {
      contract: 'platform-security-audit-event/v1',
      occurrence_id: ordinal.toString(16).padStart(32, '0'),
      actor: 'unidentified_request',
      action: 'write_rejected',
      object_kind: 'local_write_boundary',
      object_id: null,
      before_version: null,
      after_version: null,
      reason: 'WRITE_HOST_REJECTED',
      occurred_at: '2026-10-24T00:59:59.000001+00:00',
    },
    recorded_at: '2026-10-24T00:59:59.000002+00:00',
  };
}
export function auditPage(total = 23, from = total): SecurityAuditPage {
  const count = Math.min(20, from);
  const hasMore = from > count;
  return {
    contract: 'platform-security-audit-page/v1',
    checked_at: '2026-10-24T01:00:00.123456+00:00',
    snapshot_at: '2026-10-24T01:00:00.123456+00:00',
    expires_at: '2026-10-24T01:15:00.123456+00:00',
    watermark: { ordinal: total, head_id: total ? auditId(total) : null },
    items: Array.from({ length: count }, (_, index) => auditRecord(from - index)),
    has_more: hasMore,
    next_cursor: hasMore ? `opaque_${from - count}` : null,
    verification: 'page_and_anchor',
  };
}
export const auditResponse = (value: unknown = auditPage(), status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
export function pendingAuditResponse() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}
