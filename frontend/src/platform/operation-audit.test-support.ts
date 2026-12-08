/** Synthetic closed-contract fixtures, never actual operation/API/PG evidence. */
import { createHash, webcrypto } from 'node:crypto';
import type {
  OperationAuditAction,
  OperationAuditKind,
  OperationAuditPage,
  OperationAuditRecord,
  OperationAuditScope,
  OperationAuditVersionKind,
} from './operation-audit-api';

export { webcrypto as operationAuditCrypto };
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
export const operationHash = (value: unknown) =>
  createHash('sha256').update(canonical(value)).digest('hex');
export const operationObjectId = (value: number) =>
  `00000000-0000-4000-8000-${value.toString(16).padStart(12, '0')}`;
export function sealOperationRecord(value: OperationAuditRecord): OperationAuditRecord {
  const payload = { ...value } as Omit<OperationAuditRecord, 'id'> & { id?: string };
  delete payload.id;
  return { ...value, id: operationHash(payload) };
}
export function operationRecord(
  ordinal: number,
  scope: OperationAuditScope = 'real',
  action: OperationAuditAction = 'strategy.update',
): OperationAuditRecord {
  const kind = action.startsWith('account.')
    ? 'account'
    : action === 'strategy.publish'
      ? 'release'
      : action === 'strategy.instance'
        ? 'instance'
        : action === 'strategy.visibility'
          ? 'release_visibility'
          : 'draft';
  const versionKind = (
    {
      account: 'account_revision',
      release: 'release_version',
      instance: 'instance_revision',
      release_visibility: 'visibility_revision',
      draft: 'draft_revision',
    } as const
  )[kind] as OperationAuditVersionKind;
  const objectId = operationObjectId(ordinal);
  return sealOperationRecord({
    contract: 'operation-audit-record/v1',
    id: '',
    ordinal,
    scope,
    actor: { kind: 'authenticated_single_user', channel: 'http' },
    action,
    object: { kind, id: objectId },
    before_version:
      action === 'strategy.publish' || action === 'strategy.copy'
        ? {
            kind: action === 'strategy.publish' ? 'draft_revision' : 'release_version',
            object_id: operationObjectId(ordinal + 5000),
            value: 7,
          }
        : null,
    after_version: {
      kind: versionKind,
      object_id: objectId,
      value:
        action === 'account.open'
          ? 0
          : ['strategy.create', 'strategy.copy'].includes(action)
            ? 1
            : 3,
    },
    reason: action === 'strategy.validate' ? 'validation_result_saved' : 'command_recorded',
    occurred_at: '2026-10-27T01:59:59.000003+00:00',
    recorded_at: '2026-10-27T01:59:59.000001+00:00',
    result: 'recorded',
    source_ref: operationHash({ source: ordinal }),
  });
}
export function operationPage(
  total = 22,
  offset = 0,
  scope: OperationAuditScope = 'real',
  kind: OperationAuditKind = 'all',
): OperationAuditPage {
  const records = Array.from({ length: total }, (_, index) =>
    operationRecord(1000 - index * 3, scope, index % 2 ? 'account.resume' : 'strategy.update'),
  );
  return operationPageRecords(records, offset, scope, kind);
}
export function operationPageRecords(
  records: OperationAuditRecord[],
  offset = 0,
  scope: OperationAuditScope = records[0]?.scope ?? 'real',
  kind: OperationAuditKind = 'all',
): OperationAuditPage {
  const selected = records.filter(
    (record) => kind === 'all' || record.action.startsWith(kind + '.'),
  );
  const items = selected.slice(offset, offset + 20);
  const hasMore = selected.length > offset + items.length;
  const watermark = { ordinal: records[0]?.ordinal ?? 0, head_id: records[0]?.id ?? null };
  return {
    contract: 'operation-audit/v1',
    scope,
    kind,
    checked_at: offset ? '2026-10-27T02:00:01.123456+00:00' : '2026-10-27T02:00:00.123456+00:00',
    snapshot_at: '2026-10-27T02:00:00.123456+00:00',
    expires_at: '2026-10-27T02:15:00.123456+00:00',
    watermark,
    member_count: records.length,
    member_hash: operationHash({
      contract: 'operation-audit-members/v1',
      scope,
      watermark,
      members: [...records].reverse().map(({ ordinal, id }) => ({ ordinal, id })),
    }),
    items,
    has_more: hasMore,
    next_cursor: hasMore ? `closed_cursor_${scope}_${kind}_${offset + 20}` : null,
    coverage: 'strategy_and_simulation_commands',
    verification: 'full_watermark_prefix',
  };
}
export function operationResponse(value: unknown = operationPage(), status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: {
      'Content-Type': 'application/json',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
    },
  });
}
export function pendingOperationResponse() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}
