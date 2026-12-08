/** Synthetic contracts only. These helpers do not prove a filesystem/API/journal chain. */
import { createHash, webcrypto } from 'node:crypto';
import type {
  HostJournalAction,
  HostJournalPage,
  HostJournalRecord,
  HostJournalFinished,
} from './host-journal-api';
export { webcrypto as hostCrypto };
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
export const hostHash = (v: unknown) => createHash('sha256').update(canonical(v)).digest('hex');
export function sealHostRecord(row: HostJournalRecord): HostJournalRecord {
  if (row.finished) row.finished.started_sha256 = hostHash(row.started);
  const payload = { ...row };
  Reflect.deleteProperty(payload, 'id');
  return { ...row, id: hostHash(payload) };
}
export function hostRecord(
  number = 22,
  action: HostJournalAction = 'report.prepare_export',
  pending = false,
): HostJournalRecord {
  const occurrence = number.toString(16).padStart(32, '0'),
    root = '1'.repeat(32);
  const objectId = '12345678-1234-4234-8234-123456789012';
  const started: HostJournalRecord['started'] = {
    contract: 'host-journal-started/v1',
    root_id: root,
    occurrence_id: occurrence,
    action,
    actor: {
      kind: action.endsWith('.prepare_export') ? 'authenticated_single_user' : 'local_program',
      channel: action.endsWith('.prepare_export')
        ? 'http'
        : action === 'config.observed_effective'
          ? 'startup'
          : 'cli',
    },
    object: { kind: 'operation_attempt', id: occurrence },
    before_version: null,
    context: {
      api_instance_id: objectId,
      schema_revision: '0050_sensitive_access',
      source_fingerprint: 'a'.repeat(64),
      access_policy_fingerprint: null,
    },
    occurred_at: '2026-10-27T04:00:01.000003+00:00',
    recorded_at: '2026-10-27T03:59:59.000001+00:00',
  };
  const finish: HostJournalFinished = {
    contract: 'host-journal-finished/v1',
    root_id: root,
    occurrence_id: occurrence,
    started_sha256: '',
    object: { kind: 'backtest_report', id: 'b'.repeat(64), release_id: objectId, run_id: objectId },
    after_version: { kind: 'backtest_report', id: 'b'.repeat(64), sha256: 'b'.repeat(64) },
    outcome: 'prepared',
    reason: 'SOURCE_RESULT_OBSERVED',
    source_refs: [],
    details: { kind: 'report_prepared', format: 'json', bytes: 1234, sha256: 'c'.repeat(64) },
    occurred_at: '2026-10-27T04:00:02.000003+00:00',
    recorded_at: '2026-10-27T03:59:58.000001+00:00',
  };
  if (action === 'worker.control.prepare' || action === 'worker.control.stop') {
    finish.object = { kind: 'worker_control_launch', id: '2'.repeat(32) };
    finish.after_version = null;
    finish.outcome = action === 'worker.control.prepare' ? 'control_prepared' : 'stop_verified';
    finish.details =
      action === 'worker.control.prepare'
        ? { kind: 'worker_control_prepared', research_only: true }
        : { kind: 'worker_control_stopped', worker_exit_code: 0, launcher_exit_code: 0 };
  } else if (action === 'config.observed_effective') {
    finish.object = { kind: 'api_instance', id: objectId };
    finish.outcome = 'observed_effective';
    const summary = {
      market_collection_enabled: false,
      fund_distributions_enabled: false,
      fund_profiles_enabled: false,
      fund_cash_sources_enabled: false,
      stock_profiles_enabled: false,
      stock_daily_display_enabled: false,
      stock_cash_evidence_enabled: false,
      stock_share_evidence_enabled: false,
      incident_monitor_enabled: false,
      auth_enabled: true,
      database_configured: true,
      static_serving_configured: true,
      backup_schedule_configured: false,
      db_connect_timeout: 3,
    };
    finish.details = { kind: 'configuration_effective', summary };
    finish.after_version = {
      kind: 'configuration_summary',
      id: objectId,
      sha256: hostHash(summary),
    };
  } else if (action === 'backup.create' || action === 'backup.inspect') {
    finish.object = { kind: 'backup_archive', id: '2'.repeat(32), root_id: root };
    finish.outcome = action === 'backup.create' ? 'created' : 'archive_verified';
    finish.details =
      action === 'backup.create'
        ? {
            kind: 'backup_created',
            archive_verification: 'toc_only',
            retention: 'unconfirmed',
            removed_count: null,
          }
        : { kind: 'backup_inspected', archive_verification: 'toc_only' };
    finish.source_refs = [
      { kind: 'archive_manifest', id: '2'.repeat(32), sha256: 'd'.repeat(64), bytes: 100 },
    ];
    finish.after_version = { kind: 'archive_manifest', id: '2'.repeat(32), sha256: 'd'.repeat(64) };
  } else if (action === 'backup.restore') {
    finish.object = {
      kind: 'restore',
      id: '2'.repeat(32),
      backup_id: '3'.repeat(32),
      root_id: root,
    };
    finish.outcome = 'restored_verified';
    finish.details = {
      kind: 'restore_verified',
      target_retained: true,
      services_started: false,
      verification: {
        verified: true,
        table_count: 74,
        protection_count: 123,
        sequence_count: 15,
        logical_sha256: 'e'.repeat(64),
      },
    };
    finish.source_refs = [
      { kind: 'restore_receipt', id: '2'.repeat(32), sha256: 'd'.repeat(64), bytes: 100 },
    ];
    finish.after_version = { kind: 'restore_receipt', id: '2'.repeat(32), sha256: 'd'.repeat(64) };
  } else if (action === 'review_candidate.write') {
    const candidateId = 'b'.repeat(64),
      receiptHash = 'd'.repeat(64);
    finish.object = { kind: 'private_review_candidate', id: candidateId };
    finish.outcome = 'candidate_only';
    finish.after_version = {
      kind: 'review_candidate_receipt',
      id: candidateId,
      sha256: receiptHash,
    };
    finish.source_refs = [
      { kind: 'review_candidate_receipt', id: candidateId, sha256: receiptHash, bytes: 868 },
    ];
    finish.details = {
      kind: 'review_candidate_written',
      scope: 'private_engineering_review_only',
      financial_use: 'not_approved_by_packet',
      derived_business_export: 'not_granted_by_packet',
      read_clock_origin: 'caller_supplied_reader_result',
      read_started_at: '2026-10-25T21:51:52.108135+00:00',
      read_completed_at: '2026-10-25T21:51:52.369662+00:00',
      write_started_at: '2026-10-25T21:51:52.477704+00:00',
      files_verified_at: '2026-10-25T21:51:52.504551+00:00',
      files: {
        candidate: { sha256: candidateId, bytes: 411875 },
        review: { sha256: 'c'.repeat(64), bytes: 3656 },
        receipt: { sha256: receiptHash, bytes: 868 },
      },
    };
  } else if (action === 'prediction.prepare_export') {
    finish.after_version = null;
    finish.object = {
      kind: 'prediction_export',
      id: 'b'.repeat(64),
      release_id: objectId,
      config_hash: 'c'.repeat(64),
      data_mode: 'fixture',
      prediction_kind: 'formal',
      context_sha256: 'd'.repeat(64),
      as_of: '2026-10-27T04:00:00.000000+00:00',
      evaluation: { id: 'e'.repeat(64), version: 1 },
    };
  } else if (action === 'account.prepare_export') {
    finish.after_version = null;
    finish.object = {
      kind: 'account_ledger',
      id: 'b'.repeat(64),
      account_id: objectId,
      release_id: objectId,
      revision: 0,
      state_hash: 'c'.repeat(64),
      binding_hash: 'd'.repeat(64),
      data_mode: 'fixture',
    };
  } else if (action === 'comparison.prepare_export') {
    finish.after_version = null;
    finish.object = {
      kind: 'comparison_report',
      id: 'b'.repeat(64),
      pair_id: 'c'.repeat(64),
      data_mode: 'fixture',
      start_at: '2026-10-27T04:00:00.000000+00:00',
      end_at: '2026-10-28T04:00:00.000000+00:00',
      known_at: '2026-10-26T04:00:00.000000+00:00',
      published_at: '2026-10-25T04:00:00.000000+00:00',
    };
  } else if (action === 'backup.schedule.run') {
    const runId = '2'.repeat(32);
    finish.object = { kind: 'backup_schedule_run', id: runId, plan_id: '3'.repeat(32) };
    finish.outcome = 'created';
    finish.details = {
      kind: 'schedule_run_observed',
      status: 'created',
      started_at: '2026-10-27T05:00:00.000001+00:00',
      finished_at: '2026-10-27T05:00:02.000003+00:00',
      archive: {
        id: '4'.repeat(32),
        completed_at: '2026-10-27T05:00:01.000002+00:00',
        verification: 'toc_only',
      },
    };
    finish.source_refs = [
      { kind: 'schedule_run_started', id: runId, sha256: 'c'.repeat(64), bytes: 100 },
      { kind: 'schedule_run_result', id: runId, sha256: 'd'.repeat(64), bytes: 200 },
    ];
    finish.after_version = { kind: 'schedule_run_result', id: runId, sha256: 'd'.repeat(64) };
  } else if (action.startsWith('backup.schedule.')) {
    finish.object = { kind: 'backup_plan', id: '2'.repeat(32) };
    const projection = {
      plan_id: '2'.repeat(32),
      backup_root_id: root,
      schema_revision: '0050_sensitive_access',
      workspace_fingerprint: 'a'.repeat(64),
      configured_target_fingerprint: 'b'.repeat(64),
    };
    if (action === 'backup.schedule.plan') {
      finish.outcome = 'planned';
      finish.details = { kind: 'schedule_planned', safe_projection: projection };
      finish.after_version = {
        kind: 'schedule_safe_projection',
        id: '2'.repeat(32),
        sha256: hostHash(projection),
      };
    } else {
      finish.outcome = action === 'backup.schedule.install' ? 'installed' : 'removed';
      finish.details = null;
      const kind =
        action === 'backup.schedule.install'
          ? 'schedule_install_receipt'
          : 'schedule_remove_receipt';
      finish.source_refs = [{ kind, id: '2'.repeat(32), sha256: 'd'.repeat(64), bytes: 100 }];
      finish.after_version = { kind, id: '2'.repeat(32), sha256: 'd'.repeat(64) };
    }
  }
  return sealHostRecord({
    contract: 'host-journal-record/v1',
    id: '',
    started,
    finished: pending ? null : finish,
    journal_status: pending ? 'unconfirmed' : 'recorded',
  });
}
export function hostScheduleRunRecord(
  status: 'created' | 'not_due' | 'rejected' | 'unconfirmed' = 'created',
  archive = status === 'created',
): HostJournalRecord {
  const row = hostRecord(1, 'backup.schedule.run'),
    finish = row.finished!;
  if (finish.details?.kind !== 'schedule_run_observed') throw new Error('fixture');
  finish.outcome = status;
  finish.details.status = status;
  if (!archive) finish.details.archive = null;
  finish.reason =
    status === 'created'
      ? 'SOURCE_RESULT_OBSERVED'
      : status === 'not_due'
        ? 'SOURCE_NOT_DUE'
        : status === 'rejected'
          ? 'SOURCE_REJECTED'
          : 'SOURCE_OUTCOME_UNCONFIRMED';
  return sealHostRecord(row);
}
export function hostPage(total = 22, rows?: HostJournalRecord[]): HostJournalPage {
  return {
    contract: 'host-journal/v1',
    state: 'available',
    scope: 'host',
    checked_at: '2026-10-27T03:59:00.000001+00:00',
    root_id: '1'.repeat(32),
    member_count: total,
    member_hash: 'f'.repeat(64),
    items: rows ?? Array.from({ length: Math.min(total, 20) }, (_, i) => hostRecord(total - i)),
    reason_code: null,
    coverage: 'managed_configuration_backup_restore_exports',
    verification: 'full_bounded_root',
  };
}
export const disabledHostPage = (): HostJournalPage => ({
  ...hostPage(0),
  state: 'disabled',
  root_id: null,
  member_count: null,
  member_hash: null,
  reason_code: 'HOST_JOURNAL_DISABLED',
  verification: 'not_read',
});
export function hostResponse(value: unknown = hostPage(), status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: {
      'Content-Type': 'application/json',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
    },
  });
}
export function pendingHostResponse() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((yes) => {
    resolve = yes;
  });
  return { resolve, promise };
}
