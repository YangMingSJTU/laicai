import { ApiAccessError, apiFetch } from './api-fetch';

export const HOST_JOURNAL_ACTIONS = [
  'config.observed_effective',
  'backup.create',
  'backup.inspect',
  'backup.restore',
  'backup.schedule.plan',
  'backup.schedule.install',
  'backup.schedule.remove',
  'backup.schedule.run',
  'report.prepare_export',
  'prediction.prepare_export',
  'account.prepare_export',
  'comparison.prepare_export',
  'review_candidate.write',
  'worker.control.prepare',
  'worker.control.stop',
] as const;
export type HostJournalAction = (typeof HOST_JOURNAL_ACTIONS)[number];
type VersionKind =
  | 'configuration_summary'
  | 'archive_manifest'
  | 'restore_receipt'
  | 'schedule_safe_projection'
  | 'schedule_install_receipt'
  | 'schedule_remove_receipt'
  | 'schedule_run_result'
  | 'review_candidate_receipt'
  | 'backtest_report';
export type HostJournalVersion = { kind: VersionKind; id: string; sha256: string };
export type HostJournalObject =
  | { kind: 'api_instance'; id: string }
  | { kind: 'backup_archive'; id: string; root_id: string | null }
  | { kind: 'restore'; id: string; backup_id: string; root_id: string }
  | { kind: 'backup_plan'; id: string }
  | { kind: 'backup_schedule_run'; id: string; plan_id: string }
  | { kind: 'private_review_candidate'; id: string }
  | { kind: 'worker_control_launch'; id: string }
  | { kind: 'backtest_report'; id: string; release_id: string; run_id: string }
  | {
      kind: 'prediction_export';
      id: string;
      release_id: string;
      config_hash: string;
      data_mode: 'real' | 'fixture';
      prediction_kind: 'formal' | 'backfill';
      context_sha256: string;
      as_of: string;
      evaluation: { id: string; version: number } | null;
    }
  | {
      kind: 'account_ledger';
      id: string;
      account_id: string;
      release_id: string;
      revision: number;
      state_hash: string;
      binding_hash: string;
      data_mode: 'fixture';
    }
  | {
      kind: 'comparison_report';
      id: string;
      pair_id: string;
      data_mode: 'real' | 'fixture';
      start_at: string;
      end_at: string;
      known_at: string;
      published_at: string;
    };
export type ConfigurationSummary = {
  market_collection_enabled: boolean;
  fund_distributions_enabled: boolean;
  fund_profiles_enabled: boolean;
  fund_cash_sources_enabled: boolean;
  stock_profiles_enabled: boolean;
  stock_daily_display_enabled: boolean;
  stock_cash_evidence_enabled: boolean;
  stock_share_evidence_enabled: boolean;
  incident_monitor_enabled: boolean;
  auth_enabled: boolean;
  database_configured: boolean;
  static_serving_configured: boolean;
  backup_schedule_configured: boolean;
  db_connect_timeout: number;
};
type ConfigurationSummaryV2 = ConfigurationSummary & {
  intraday_monitor_enabled: boolean;
  intraday_source_fingerprint: string | null;
};
type SafeProjection = {
  plan_id: string;
  backup_root_id: string;
  schema_revision: string;
  workspace_fingerprint: string;
  configured_target_fingerprint: string;
};
type CandidateFileMeta = { sha256: string; bytes: number };
export type HostJournalCandidateFiles = Record<
  'candidate' | 'review' | 'receipt',
  CandidateFileMeta
>;
export type HostJournalDetails =
  | { kind: 'configuration_effective'; summary: ConfigurationSummary }
  | { kind: 'configuration_effective_v2'; summary: ConfigurationSummaryV2 }
  | { kind: 'worker_control_prepared'; research_only: boolean }
  | { kind: 'worker_control_stopped'; worker_exit_code: 0; launcher_exit_code: 0 }
  | {
      kind: 'backup_created';
      archive_verification: 'toc_only';
      retention: 'confirmed' | 'unconfirmed';
      removed_count: number | null;
    }
  | { kind: 'backup_inspected'; archive_verification: 'toc_only' }
  | {
      kind: 'restore_verified';
      target_retained: true;
      services_started: false;
      verification: {
        verified: true;
        table_count: number;
        protection_count: number;
        sequence_count: number;
        logical_sha256: string;
      };
    }
  | { kind: 'schedule_planned'; safe_projection: SafeProjection }
  | {
      kind: 'schedule_run_observed';
      status: 'created' | 'not_due' | 'rejected' | 'unconfirmed';
      started_at: string;
      finished_at: string;
      archive: { id: string; completed_at: string; verification: 'toc_only' } | null;
    }
  | { kind: 'report_prepared'; format: 'json' | 'csv'; bytes: number; sha256: string }
  | {
      kind: 'review_candidate_written';
      scope: 'private_engineering_review_only';
      financial_use: 'not_approved_by_packet';
      derived_business_export: 'not_granted_by_packet';
      read_clock_origin: 'caller_supplied_reader_result';
      read_started_at: string;
      read_completed_at: string;
      write_started_at: string;
      files_verified_at: string;
      files: HostJournalCandidateFiles;
    };
type Outcome =
  | 'observed_effective'
  | 'created'
  | 'archive_verified'
  | 'restored_verified'
  | 'planned'
  | 'installed'
  | 'removed'
  | 'prepared'
  | 'candidate_only'
  | 'control_prepared'
  | 'stop_verified'
  | 'not_due'
  | 'disabled'
  | 'rejected'
  | 'unconfirmed';
type Reason =
  | 'SOURCE_RESULT_OBSERVED'
  | 'SOURCE_REJECTED'
  | 'SOURCE_OUTCOME_UNCONFIRMED'
  | 'SOURCE_DISABLED'
  | 'SOURCE_NOT_DUE';
export type HostJournalStarted = {
  contract: 'host-journal-started/v1';
  root_id: string;
  occurrence_id: string;
  action: HostJournalAction;
  actor: {
    kind: 'authenticated_single_user' | 'unauthenticated_request' | 'local_program';
    channel: 'http' | 'cli' | 'startup';
  };
  object: { kind: 'operation_attempt'; id: string };
  before_version: HostJournalVersion | null;
  context: {
    api_instance_id: string | null;
    schema_revision: string | null;
    source_fingerprint: string | null;
    access_policy_fingerprint: string | null;
  };
  occurred_at: string;
  recorded_at: string;
};
type LegacyHostJournalSourceRef = {
  kind:
    | 'archive_manifest'
    | 'restore_receipt'
    | 'schedule_install_receipt'
    | 'schedule_remove_receipt'
    | 'schedule_run_started'
    | 'schedule_run_result';
  id: string;
  sha256: string;
  bytes: number;
};
type CandidateReceiptSourceRef = {
  kind: 'review_candidate_receipt';
  id: string;
  sha256: string;
  bytes: number;
};
export type HostJournalFinished = {
  contract: 'host-journal-finished/v1';
  root_id: string;
  occurrence_id: string;
  started_sha256: string;
  object: HostJournalObject | null;
  after_version: HostJournalVersion | null;
  outcome: Outcome;
  reason: Reason;
  source_refs: (LegacyHostJournalSourceRef | CandidateReceiptSourceRef)[];
  details: HostJournalDetails | null;
  occurred_at: string;
  recorded_at: string;
};
export type HostJournalRecord = {
  contract: 'host-journal-record/v1';
  id: string;
  started: HostJournalStarted;
  finished: HostJournalFinished | null;
  journal_status: 'recorded' | 'unconfirmed';
};
export type HostJournalPage = {
  contract: 'host-journal/v1';
  state: 'disabled' | 'available' | 'unconfirmed';
  scope: 'host';
  checked_at: string;
  root_id: string | null;
  member_count: number | null;
  member_hash: string | null;
  items: HostJournalRecord[];
  reason_code:
    | 'HOST_JOURNAL_DISABLED'
    | 'HOST_JOURNAL_UNCONFIRMED'
    | 'HOST_JOURNAL_CAPACITY'
    | null;
  coverage: 'managed_configuration_backup_restore_exports';
  verification: 'full_bounded_root' | 'not_read';
};
export class HostJournalError extends Error {
  constructor(readonly code: 'UNAVAILABLE' | 'WITHDRAWN' | 'INVALID_RESPONSE' | 'CAPACITY') {
    super(code);
    this.name = 'HostJournalError';
  }
}
const invalid = () => new HostJournalError('INVALID_RESPONSE');
function requireValue(value: unknown): asserts value {
  if (!value) throw invalid();
}
function exact(value: unknown, keys: readonly string[]): asserts value is Record<string, unknown> {
  requireValue(
    value !== null &&
      typeof value === 'object' &&
      !Array.isArray(value) &&
      [Object.prototype, null].includes(Object.getPrototypeOf(value)) &&
      Object.keys(value).length === keys.length &&
      keys.every((key) => Object.hasOwn(value, key)),
  );
}
const id = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{32}$/.test(v);
const hash = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(v);
const revision = (v: unknown): v is string =>
  typeof v === 'string' && /^[0-9]{4}_[a-z][a-z0-9_]{0,80}$/.test(v);
const count = (v: unknown, min = 0, max = Number.MAX_SAFE_INTEGER): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && !Object.is(v, -0) && v >= min && v <= max;
function member<T extends string>(v: unknown, values: readonly T[]): v is T {
  return typeof v === 'string' && values.includes(v as T);
}
function nullable(v: unknown, test: (v: unknown) => boolean) {
  return v === null || test(v);
}
export function hostJournalUtc(v: unknown): { canonical: string; micros: bigint } {
  requireValue(typeof v === 'string');
  const match =
    /^(\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(v);
  requireValue(match && !v.startsWith('0000'));
  const seconds = Date.parse(match[1] + 'Z');
  requireValue(
    Number.isFinite(seconds) && new Date(seconds).toISOString().slice(0, 19) === match[1],
  );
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
export async function hostJournalDigest(v: unknown): Promise<string> {
  try {
    return Array.from(
      new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(canonical(v)))),
      (b) => b.toString(16).padStart(2, '0'),
    ).join('');
  } catch {
    throw invalid();
  }
}
type ReferenceKind = VersionKind | 'schedule_run_started';
const references: Record<HostJournalAction, ReferenceKind[]> = {
  'config.observed_effective': ['configuration_summary'],
  'backup.create': ['archive_manifest'],
  'backup.inspect': ['archive_manifest'],
  'backup.restore': ['restore_receipt'],
  'backup.schedule.plan': ['schedule_safe_projection'],
  'backup.schedule.install': ['schedule_safe_projection', 'schedule_install_receipt'],
  'backup.schedule.remove': [
    'schedule_safe_projection',
    'schedule_install_receipt',
    'schedule_remove_receipt',
  ],
  'backup.schedule.run': ['schedule_run_started', 'schedule_run_result'],
  'report.prepare_export': ['backtest_report'],
  'prediction.prepare_export': [],
  'account.prepare_export': [],
  'comparison.prepare_export': [],
  'review_candidate.write': ['review_candidate_receipt'],
  'worker.control.prepare': [],
  'worker.control.stop': [],
};
const afterReferences: Record<HostJournalAction, ReferenceKind[]> = {
  ...references,
  'backup.schedule.install': ['schedule_install_receipt'],
  'backup.schedule.remove': ['schedule_remove_receipt'],
  'backup.schedule.run': ['schedule_run_result'],
};
function version(v: unknown, action: HostJournalAction, after = false): HostJournalVersion | null {
  if (v === null) return null;
  requireValue(!['backup.schedule.run', 'review_candidate.write'].includes(action) || after);
  exact(v, ['kind', 'id', 'sha256']);
  requireValue(member(v.kind, (after ? afterReferences : references)[action]) && hash(v.sha256));
  requireValue(
    v.kind === 'configuration_summary'
      ? uuid(v.id)
      : v.kind === 'backtest_report'
        ? hash(v.id) && v.id === v.sha256
        : v.kind === 'review_candidate_receipt'
          ? hash(v.id)
          : id(v.id),
  );
  return v as HostJournalVersion;
}
function object(v: unknown): HostJournalObject | null {
  if (v === null) return null;
  requireValue(v && typeof v === 'object' && !Array.isArray(v));
  const kind = (v as Record<string, unknown>).kind;
  if (kind === 'api_instance' || kind === 'backup_plan' || kind === 'worker_control_launch') {
    exact(v, ['kind', 'id']);
    requireValue(kind === 'api_instance' ? uuid(v.id) : id(v.id));
  } else if (kind === 'backup_schedule_run') {
    exact(v, ['kind', 'id', 'plan_id']);
    requireValue(id(v.id) && id(v.plan_id));
  } else if (kind === 'private_review_candidate') {
    exact(v, ['kind', 'id']);
    requireValue(hash(v.id));
  } else if (kind === 'backup_archive') {
    exact(v, ['kind', 'id', 'root_id']);
    requireValue(id(v.id) && nullable(v.root_id, id));
  } else if (kind === 'restore') {
    exact(v, ['kind', 'id', 'backup_id', 'root_id']);
    requireValue(id(v.id) && id(v.backup_id) && id(v.root_id));
  } else if (kind === 'backtest_report') {
    exact(v, ['kind', 'id', 'release_id', 'run_id']);
    requireValue(hash(v.id) && uuid(v.release_id) && uuid(v.run_id));
  } else if (kind === 'prediction_export') {
    exact(v, [
      'kind',
      'id',
      'release_id',
      'config_hash',
      'data_mode',
      'prediction_kind',
      'context_sha256',
      'as_of',
      'evaluation',
    ]);
    requireValue(
      hash(v.id) &&
        uuid(v.release_id) &&
        hash(v.config_hash) &&
        member(v.data_mode, ['real', 'fixture']) &&
        member(v.prediction_kind, ['formal', 'backfill']) &&
        hash(v.context_sha256),
    );
    if (v.evaluation !== null) {
      exact(v.evaluation, ['id', 'version']);
      requireValue(hash(v.evaluation.id) && count(v.evaluation.version, 1));
    }
    return { ...v, as_of: hostJournalUtc(v.as_of).canonical } as HostJournalObject;
  } else if (kind === 'account_ledger') {
    exact(v, [
      'kind',
      'id',
      'account_id',
      'release_id',
      'revision',
      'state_hash',
      'binding_hash',
      'data_mode',
    ]);
    requireValue(
      hash(v.id) &&
        uuid(v.account_id) &&
        uuid(v.release_id) &&
        count(v.revision) &&
        hash(v.state_hash) &&
        hash(v.binding_hash) &&
        v.data_mode === 'fixture',
    );
  } else if (kind === 'comparison_report') {
    exact(v, [
      'kind',
      'id',
      'pair_id',
      'data_mode',
      'start_at',
      'end_at',
      'known_at',
      'published_at',
    ]);
    requireValue(hash(v.id) && hash(v.pair_id) && member(v.data_mode, ['real', 'fixture']));
    const start = hostJournalUtc(v.start_at),
      end = hostJournalUtc(v.end_at);
    requireValue(start.micros <= end.micros);
    return {
      ...v,
      start_at: start.canonical,
      end_at: end.canonical,
      known_at: hostJournalUtc(v.known_at).canonical,
      published_at: hostJournalUtc(v.published_at).canonical,
    } as HostJournalObject;
  } else throw invalid();
  return v as HostJournalObject;
}
function details(
  v: unknown,
  outcome: Outcome,
  action: HostJournalAction,
): HostJournalDetails | null {
  if (action === 'worker.control.prepare' || action === 'worker.control.stop') {
    if (v === null) {
      requireValue(outcome === 'unconfirmed');
      return null;
    }
    if (action === 'worker.control.prepare') {
      exact(v, ['kind', 'research_only']);
      requireValue(
        outcome === 'control_prepared' &&
          v.kind === 'worker_control_prepared' &&
          typeof v.research_only === 'boolean',
      );
    } else {
      exact(v, ['kind', 'worker_exit_code', 'launcher_exit_code']);
      requireValue(
        outcome === 'stop_verified' &&
          v.kind === 'worker_control_stopped' &&
          count(v.worker_exit_code) &&
          v.worker_exit_code === 0 &&
          count(v.launcher_exit_code) &&
          v.launcher_exit_code === 0,
      );
    }
    return v as HostJournalDetails;
  }
  if (action === 'review_candidate.write') {
    if (v === null) {
      requireValue(outcome === 'unconfirmed');
      return null;
    }
    exact(v, [
      'kind',
      'scope',
      'financial_use',
      'derived_business_export',
      'read_clock_origin',
      'read_started_at',
      'read_completed_at',
      'write_started_at',
      'files_verified_at',
      'files',
    ]);
    requireValue(
      outcome === 'candidate_only' &&
        v.kind === 'review_candidate_written' &&
        v.scope === 'private_engineering_review_only' &&
        v.financial_use === 'not_approved_by_packet' &&
        v.derived_business_export === 'not_granted_by_packet' &&
        v.read_clock_origin === 'caller_supplied_reader_result',
    );
    exact(v.files, ['candidate', 'review', 'receipt']);
    let total = 0;
    for (const role of ['candidate', 'review', 'receipt'] as const) {
      const meta = v.files[role];
      exact(meta, ['sha256', 'bytes']);
      requireValue(
        hash(meta.sha256) && count(meta.bytes, 1, role === 'receipt' ? 65536 : 16777216),
      );
      total += Number(meta.bytes);
    }
    requireValue(total <= 16777216);
    const start = hostJournalUtc(v.read_started_at),
      read = hostJournalUtc(v.read_completed_at),
      write = hostJournalUtc(v.write_started_at),
      verified = hostJournalUtc(v.files_verified_at);
    requireValue(
      start.micros <= read.micros && read.micros <= write.micros && write.micros <= verified.micros,
    );
    return {
      ...v,
      read_started_at: start.canonical,
      read_completed_at: read.canonical,
      write_started_at: write.canonical,
      files_verified_at: verified.canonical,
    } as HostJournalDetails;
  }
  if (action === 'backup.schedule.run') {
    if (v === null) {
      requireValue(outcome === 'unconfirmed');
      return null;
    }
    exact(v, ['kind', 'status', 'started_at', 'finished_at', 'archive']);
    requireValue(
      v.kind === 'schedule_run_observed' &&
        member(v.status, ['created', 'not_due', 'rejected', 'unconfirmed']) &&
        v.status === outcome,
    );
    const start = hostJournalUtc(v.started_at),
      finish = hostJournalUtc(v.finished_at);
    requireValue(start.micros <= finish.micros);
    let archive = null;
    if (v.archive !== null) {
      exact(v.archive, ['id', 'completed_at', 'verification']);
      const completed = hostJournalUtc(v.archive.completed_at);
      requireValue(
        id(v.archive.id) &&
          v.archive.verification === 'toc_only' &&
          start.micros <= completed.micros &&
          completed.micros <= finish.micros &&
          member(v.status, ['created', 'unconfirmed']),
      );
      archive = {
        id: v.archive.id,
        completed_at: completed.canonical,
        verification: 'toc_only' as const,
      };
    }
    requireValue(v.status !== 'created' || archive !== null);
    return {
      kind: 'schedule_run_observed',
      status: v.status,
      started_at: start.canonical,
      finished_at: finish.canonical,
      archive,
    };
  }
  if (
    ![
      'observed_effective',
      'created',
      'archive_verified',
      'restored_verified',
      'planned',
      'prepared',
    ].includes(outcome)
  ) {
    requireValue(v === null);
    return null;
  }
  if (outcome === 'observed_effective') {
    exact(v, ['kind', 'summary']);
    requireValue(v.kind === 'configuration_effective' || v.kind === 'configuration_effective_v2');
    const flags = [
      'market_collection_enabled',
      'fund_distributions_enabled',
      'fund_profiles_enabled',
      'fund_cash_sources_enabled',
      'stock_profiles_enabled',
      'stock_daily_display_enabled',
      'stock_cash_evidence_enabled',
      'stock_share_evidence_enabled',
      'incident_monitor_enabled',
      'auth_enabled',
      'database_configured',
      'static_serving_configured',
      'backup_schedule_configured',
    ];
    const current = v.kind === 'configuration_effective_v2';
    exact(v.summary, [
      ...flags,
      'db_connect_timeout',
      ...(current ? ['intraday_monitor_enabled', 'intraday_source_fingerprint'] : []),
    ]);
    const summary = v.summary;
    requireValue(
      flags.every((k) => typeof summary[k] === 'boolean') &&
        count(summary.db_connect_timeout, 1, 10),
    );
    if (current)
      requireValue(
        typeof summary.intraday_monitor_enabled === 'boolean' &&
          nullable(summary.intraday_source_fingerprint, hash),
      );
  } else if (outcome === 'created') {
    exact(v, ['kind', 'archive_verification', 'retention', 'removed_count']);
    requireValue(
      v.kind === 'backup_created' &&
        v.archive_verification === 'toc_only' &&
        member(v.retention, ['confirmed', 'unconfirmed']) &&
        (v.retention === 'confirmed' ? count(v.removed_count, 0, 2000) : v.removed_count === null),
    );
  } else if (outcome === 'archive_verified') {
    exact(v, ['kind', 'archive_verification']);
    requireValue(v.kind === 'backup_inspected' && v.archive_verification === 'toc_only');
  } else if (outcome === 'restored_verified') {
    exact(v, ['kind', 'target_retained', 'services_started', 'verification']);
    exact(v.verification, [
      'verified',
      'table_count',
      'protection_count',
      'sequence_count',
      'logical_sha256',
    ]);
    const proof = v.verification;
    requireValue(
      v.kind === 'restore_verified' &&
        v.target_retained === true &&
        v.services_started === false &&
        proof.verified === true &&
        count(proof.table_count, 1) &&
        count(proof.protection_count, 1) &&
        count(proof.sequence_count, 1) &&
        hash(proof.logical_sha256),
    );
  } else if (outcome === 'planned') {
    exact(v, ['kind', 'safe_projection']);
    exact(v.safe_projection, [
      'plan_id',
      'backup_root_id',
      'schema_revision',
      'workspace_fingerprint',
      'configured_target_fingerprint',
    ]);
    const plan = v.safe_projection;
    requireValue(
      v.kind === 'schedule_planned' &&
        id(plan.plan_id) &&
        id(plan.backup_root_id) &&
        revision(plan.schema_revision) &&
        hash(plan.workspace_fingerprint) &&
        hash(plan.configured_target_fingerprint),
    );
  } else {
    exact(v, ['kind', 'format', 'bytes', 'sha256']);
    requireValue(
      v.kind === 'report_prepared' &&
        member(v.format, ['json', 'csv']) &&
        count(v.bytes, 1) &&
        hash(v.sha256),
    );
  }
  return v as HostJournalDetails;
}
const outcomes: Record<HostJournalAction, Outcome[]> = {
  'config.observed_effective': ['observed_effective'],
  'backup.create': ['created', 'not_due', 'disabled'],
  'backup.inspect': ['archive_verified', 'disabled'],
  'backup.restore': ['restored_verified', 'disabled'],
  'backup.schedule.plan': ['planned', 'disabled'],
  'backup.schedule.install': ['installed'],
  'backup.schedule.remove': ['removed'],
  'backup.schedule.run': ['created', 'not_due'],
  'report.prepare_export': ['prepared'],
  'prediction.prepare_export': ['prepared'],
  'account.prepare_export': ['prepared'],
  'comparison.prepare_export': ['prepared'],
  'review_candidate.write': ['candidate_only'],
  'worker.control.prepare': ['control_prepared'],
  'worker.control.stop': ['stop_verified'],
};
const objects: Record<HostJournalAction, HostJournalObject['kind']> = {
  'config.observed_effective': 'api_instance',
  'backup.create': 'backup_archive',
  'backup.inspect': 'backup_archive',
  'backup.restore': 'restore',
  'backup.schedule.plan': 'backup_plan',
  'backup.schedule.install': 'backup_plan',
  'backup.schedule.remove': 'backup_plan',
  'backup.schedule.run': 'backup_schedule_run',
  'report.prepare_export': 'backtest_report',
  'prediction.prepare_export': 'prediction_export',
  'account.prepare_export': 'account_ledger',
  'comparison.prepare_export': 'comparison_report',
  'review_candidate.write': 'private_review_candidate',
  'worker.control.prepare': 'worker_control_launch',
  'worker.control.stop': 'worker_control_launch',
};
async function record(v: unknown): Promise<HostJournalRecord> {
  exact(v, ['contract', 'id', 'started', 'finished', 'journal_status']);
  requireValue(v.contract === 'host-journal-record/v1' && hash(v.id));
  exact(v.started, [
    'contract',
    'root_id',
    'occurrence_id',
    'action',
    'actor',
    'object',
    'before_version',
    'context',
    'occurred_at',
    'recorded_at',
  ]);
  const s = v.started;
  exact(s.actor, ['kind', 'channel']);
  exact(s.object, ['kind', 'id']);
  exact(s.context, [
    'api_instance_id',
    'schema_revision',
    'source_fingerprint',
    'access_policy_fingerprint',
  ]);
  requireValue(
    s.contract === 'host-journal-started/v1' &&
      id(s.root_id) &&
      id(s.occurrence_id) &&
      member(s.action, HOST_JOURNAL_ACTIONS) &&
      s.object.kind === 'operation_attempt' &&
      s.object.id === s.occurrence_id &&
      member(s.actor.kind, [
        'authenticated_single_user',
        'unauthenticated_request',
        'local_program',
      ]) &&
      member(s.actor.channel, ['http', 'cli', 'startup']) &&
      (s.actor.kind === 'local_program') === (s.actor.channel !== 'http') &&
      s.actor.channel ===
        (s.action === 'config.observed_effective'
          ? 'startup'
          : s.action.endsWith('.prepare_export')
            ? 'http'
            : 'cli') &&
      nullable(s.context.api_instance_id, uuid) &&
      nullable(s.context.schema_revision, revision) &&
      nullable(s.context.source_fingerprint, hash) &&
      nullable(s.context.access_policy_fingerprint, hash),
  );
  const started = {
    ...s,
    before_version: version(s.before_version, s.action),
    occurred_at: hostJournalUtc(s.occurred_at).canonical,
    recorded_at: hostJournalUtc(s.recorded_at).canonical,
  } as HostJournalStarted;
  let finished: HostJournalFinished | null = null;
  if (v.finished === null) requireValue(v.journal_status === 'unconfirmed');
  else {
    requireValue(v.journal_status === 'recorded');
    exact(v.finished, [
      'contract',
      'root_id',
      'occurrence_id',
      'started_sha256',
      'object',
      'after_version',
      'outcome',
      'reason',
      'source_refs',
      'details',
      'occurred_at',
      'recorded_at',
    ]);
    const f = v.finished;
    requireValue(
      f.contract === 'host-journal-finished/v1' &&
        f.root_id === started.root_id &&
        f.occurrence_id === started.occurrence_id &&
        f.started_sha256 === (await hostJournalDigest(started)) &&
        member(f.outcome, [...outcomes[started.action], 'rejected', 'unconfirmed']),
    );
    const reason = {
      rejected: 'SOURCE_REJECTED',
      unconfirmed: 'SOURCE_OUTCOME_UNCONFIRMED',
      disabled: 'SOURCE_DISABLED',
      not_due: 'SOURCE_NOT_DUE',
    } as const;
    requireValue(
      f.reason === (reason[f.outcome as keyof typeof reason] ?? 'SOURCE_RESULT_OBSERVED'),
    );
    const obj = object(f.object),
      after = version(f.after_version, started.action, true),
      detail = details(f.details, f.outcome, started.action);
    requireValue(
      obj === null
        ? member(f.outcome, ['rejected', 'unconfirmed', 'disabled', 'not_due'])
        : obj.kind === objects[started.action],
    );
    requireValue(Array.isArray(f.source_refs) && f.source_refs.length <= 16);
    const refs = f.source_refs.map((r: unknown) => {
      exact(r, ['kind', 'id', 'sha256', 'bytes']);
      requireValue(
        member(r.kind, [
          'archive_manifest',
          'restore_receipt',
          'schedule_install_receipt',
          'schedule_remove_receipt',
          'schedule_run_started',
          'schedule_run_result',
          'review_candidate_receipt',
        ]) &&
          references[started.action].includes(r.kind) &&
          (r.kind === 'review_candidate_receipt' ? hash(r.id) : id(r.id)) &&
          obj !== null &&
          r.id === obj.id &&
          hash(r.sha256) &&
          count(
            r.bytes,
            1,
            r.kind === 'review_candidate_receipt' ? 65536 : Number.MAX_SAFE_INTEGER,
          ),
      );
      return r as HostJournalFinished['source_refs'][number];
    });
    requireValue(new Set(refs.map((r) => `${r.kind}:${r.id}`)).size === refs.length);
    if (started.action === 'worker.control.prepare' || started.action === 'worker.control.stop') {
      requireValue(started.before_version === null && after === null && refs.length === 0);
      if (f.outcome === 'unconfirmed') requireValue(obj === null && detail === null);
      else
        requireValue(
          obj?.kind === 'worker_control_launch' &&
            (started.action === 'worker.control.prepare'
              ? f.outcome === 'control_prepared' && detail?.kind === 'worker_control_prepared'
              : f.outcome === 'stop_verified' && detail?.kind === 'worker_control_stopped'),
        );
    }
    if (started.action === 'review_candidate.write') {
      requireValue(started.before_version === null);
      if (f.outcome === 'unconfirmed')
        requireValue(obj === null && detail === null && after === null && refs.length === 0);
      else {
        requireValue(
          f.outcome === 'candidate_only' &&
            obj?.kind === 'private_review_candidate' &&
            detail?.kind === 'review_candidate_written' &&
            after?.kind === 'review_candidate_receipt' &&
            refs.length === 1 &&
            refs[0].kind === 'review_candidate_receipt',
        );
        requireValue(
          obj.id === detail.files.candidate.sha256 &&
            refs[0].id === obj.id &&
            after.id === obj.id &&
            after.sha256 === refs[0].sha256 &&
            refs[0].sha256 === detail.files.receipt.sha256 &&
            refs[0].bytes === detail.files.receipt.bytes,
        );
      }
    }
    if (started.action === 'backup.schedule.run') {
      requireValue(started.before_version === null);
      if (obj === null)
        requireValue(
          f.outcome === 'unconfirmed' && detail === null && after === null && refs.length === 0,
        );
      else
        requireValue(
          obj.kind === 'backup_schedule_run' &&
            detail?.kind === 'schedule_run_observed' &&
            after?.kind === 'schedule_run_result' &&
            refs.length === 2 &&
            refs.every((ref) => ref.bytes <= 65536) &&
            refs[0].kind === 'schedule_run_started' &&
            refs[1].kind === 'schedule_run_result',
        );
    }
    if (after !== null) {
      requireValue(obj !== null && after.id === obj.id);
      if (after.kind === 'configuration_summary')
        requireValue(
          (detail?.kind === 'configuration_effective' ||
            detail?.kind === 'configuration_effective_v2') &&
            after.sha256 === (await hostJournalDigest(detail.summary)),
        );
      else if (after.kind === 'schedule_safe_projection')
        requireValue(
          detail?.kind === 'schedule_planned' &&
            after.sha256 === (await hostJournalDigest(detail.safe_projection)),
        );
      else if (after.kind !== 'backtest_report')
        requireValue(
          refs.some((r) => r.kind === after.kind && r.id === after.id && r.sha256 === after.sha256),
        );
    }
    if (detail?.kind === 'schedule_planned')
      requireValue(obj !== null && obj.id === detail.safe_projection.plan_id);
    if (started.action === 'config.observed_effective' && f.outcome === 'observed_effective')
      requireValue(
        started.context.api_instance_id !== null && obj?.id === started.context.api_instance_id,
      );
    finished = {
      ...f,
      object: obj,
      after_version: after,
      source_refs: refs,
      details: detail,
      occurred_at: hostJournalUtc(f.occurred_at).canonical,
      recorded_at: hostJournalUtc(f.recorded_at).canonical,
    } as HostJournalFinished;
    requireValue(new TextEncoder().encode(canonical(finished)).length <= 65536);
  }
  requireValue(new TextEncoder().encode(canonical(started)).length <= 65536);
  const normalized = {
    contract: 'host-journal-record/v1' as const,
    started,
    finished,
    journal_status: v.journal_status as HostJournalRecord['journal_status'],
  };
  requireValue(v.id === (await hostJournalDigest(normalized)));
  const result = { id: v.id, ...normalized };
  requireValue(new TextEncoder().encode(canonical(result)).length <= 65536);
  return result;
}
export async function parseHostJournalPage(v: unknown): Promise<HostJournalPage> {
  exact(v, [
    'contract',
    'state',
    'scope',
    'checked_at',
    'root_id',
    'member_count',
    'member_hash',
    'items',
    'reason_code',
    'coverage',
    'verification',
  ]);
  requireValue(
    v.contract === 'host-journal/v1' &&
      member(v.state, ['disabled', 'available', 'unconfirmed']) &&
      v.scope === 'host' &&
      v.coverage === 'managed_configuration_backup_restore_exports' &&
      nullable(v.root_id, id) &&
      Array.isArray(v.items) &&
      v.items.length <= 20,
  );
  const checked = hostJournalUtc(v.checked_at).canonical;
  const items = await Promise.all(v.items.map(record));
  if (v.state === 'available') {
    requireValue(
      id(v.root_id) &&
        count(v.member_count, 0, 1000) &&
        hash(v.member_hash) &&
        v.reason_code === null &&
        v.verification === 'full_bounded_root' &&
        items.length === Math.min(v.member_count, 20) &&
        items.every((r) => r.started.root_id === v.root_id) &&
        new Set(items.map((r) => r.started.occurrence_id)).size === items.length,
    );
    for (let i = 1; i < items.length; i++) {
      const before = items[i - 1].started,
        current = items[i].started;
      const a = hostJournalUtc(before.occurred_at).micros,
        b = hostJournalUtc(current.occurred_at).micros;
      requireValue(a > b || (a === b && before.occurrence_id > current.occurrence_id));
    }
  } else {
    requireValue(
      v.member_count === null &&
        v.member_hash === null &&
        items.length === 0 &&
        v.verification === 'not_read',
    );
    requireValue(
      v.state === 'disabled'
        ? v.root_id === null && v.reason_code === 'HOST_JOURNAL_DISABLED'
        : member(v.reason_code, ['HOST_JOURNAL_UNCONFIRMED', 'HOST_JOURNAL_CAPACITY']),
    );
  }
  const result = { ...v, checked_at: checked, items } as HostJournalPage;
  requireValue(new TextEncoder().encode(canonical(result)).length <= 1048576);
  return result;
}
// Reject duplicate keys and non-integer wire numbers before structural admission.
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
        requireValue(!current.keys.has(key));
        current.keys.add(key);
        current.key = false;
      }
    } else if (token === '{' || token === '[')
      stack.push({ object: token === '{', keys: new Set(), key: token === '{' });
    else if (token === '}' || token === ']') stack.pop();
    else if (token === ',' && stack.at(-1)?.object) stack.at(-1)!.key = true;
    else if (/[0-9-]/.test(token)) {
      const number = /^[0-9eE+.-]+/.exec(text.slice(index))![0];
      requireValue(/^(?:0|[1-9][0-9]*)$/.test(number) && Number.isSafeInteger(Number(number)));
      index += number.length - 1;
    }
  }
  return value;
}
function aborted(signal?: AbortSignal) {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
}
export async function getHostJournal(signal?: AbortSignal): Promise<HostJournalPage> {
  aborted(signal);
  let response: Response;
  try {
    response = await apiFetch('/api/v1/system/host-journal', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch (e) {
    aborted(signal);
    throw new HostJournalError(e instanceof ApiAccessError ? 'WITHDRAWN' : 'UNAVAILABLE');
  }
  aborted(signal);
  if ([401, 403, 404].includes(response.status)) throw new HostJournalError('WITHDRAWN');
  if (response.status === 503) {
    let code: HostJournalError['code'] = 'UNAVAILABLE';
    try {
      const length = response.headers.get('content-length');
      requireValue(
        !response.redirected &&
          (length === null || (/^(?:0|[1-9][0-9]*)$/.test(length) && Number(length) <= 4096)) &&
          /^application\/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?$/i.test(
            response.headers.get('content-type') ?? '',
          ) &&
          /(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '') &&
          response.headers.get('x-content-type-options')?.toLowerCase() === 'nosniff',
      );
      const raw = await response.text();
      aborted(signal);
      requireValue(new TextEncoder().encode(raw).length <= 4096);
      const error = strictJson(raw);
      exact(error, ['detail']);
      exact(error.detail, ['code', 'message']);
      if (
        error.detail.code === 'HOST_JOURNAL_CAPACITY' &&
        error.detail.message ===
          '本机目录超过1000次操作的完整读取上限，当前列表未确认；请保留原件并使用新的记录目录。'
      )
        code = 'CAPACITY';
    } catch (e) {
      aborted(signal);
      if (e instanceof ApiAccessError) code = 'WITHDRAWN';
    }
    throw new HostJournalError(code);
  }
  if (response.status !== 200) throw new HostJournalError('UNAVAILABLE');
  const length = response.headers.get('content-length');
  requireValue(
    !response.redirected &&
      (length === null || (/^(?:0|[1-9][0-9]*)$/.test(length) && Number(length) <= 1048576)) &&
      /^application\/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?$/i.test(
        response.headers.get('content-type') ?? '',
      ) &&
      /(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '') &&
      response.headers.get('x-content-type-options')?.toLowerCase() === 'nosniff',
  );
  try {
    const raw = await response.text();
    aborted(signal);
    requireValue(new TextEncoder().encode(raw).length <= 1048576);
    const page = await parseHostJournalPage(strictJson(raw));
    aborted(signal);
    return page;
  } catch (e) {
    aborted(signal);
    throw new HostJournalError(e instanceof ApiAccessError ? 'WITHDRAWN' : 'INVALID_RESPONSE');
  }
}
