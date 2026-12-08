import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { admitApiAccess, configureApiAccess, retireApiAccess } from './api-fetch';
import {
  getHostJournal,
  HOST_JOURNAL_ACTIONS,
  hostJournalUtc,
  parseHostJournalPage,
  type HostJournalRecord,
} from './host-journal-api';
import {
  disabledHostPage,
  hostCrypto,
  hostHash,
  hostPage,
  hostRecord,
  hostResponse,
  hostScheduleRunRecord,
  pendingHostResponse,
  sealHostRecord,
} from './host-journal.test-support';
beforeEach(() => {
  configureApiAccess(false);
  vi.stubGlobal('crypto', hostCrypto);
});
afterEach(() => {
  configureApiAccess(false);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
const invalid = { code: 'INVALID_RESPONSE' };
async function rowAdmission(row: HostJournalRecord) {
  return parseHostJournalPage(hostPage(1, [sealHostRecord(row)]));
}
describe('Worker control observes returned results without private control artifacts', () => {
  const actions = ['worker.control.prepare', 'worker.control.stop'] as const;
  it.each(actions)(
    'admits exact %s launch Identity32 with no versions or source hashes',
    async (action) => {
      const row = hostRecord(1, action),
        admitted = (await rowAdmission(row)).items[0];
      expect(admitted).toEqual(row);
      expect(admitted.finished!.object).toEqual({
        kind: 'worker_control_launch',
        id: '2'.repeat(32),
      });
      expect(admitted.started.before_version).toBeNull();
      expect(admitted.finished!.after_version).toBeNull();
      expect(admitted.finished!.source_refs).toEqual([]);
    },
  );
  it.each([false, true])(
    'preserves the original prepare research_only=%s input',
    async (researchOnly) => {
      const row = hostRecord(1, 'worker.control.prepare');
      row.finished!.details = { kind: 'worker_control_prepared', research_only: researchOnly };
      expect((await rowAdmission(row)).items[0].finished!.details).toEqual(row.finished!.details);
    },
  );
  it.each([0, 1, 'true', null, []])(
    'rejects non-boolean prepare input %j after resealing',
    async (value) => {
      const row = hostRecord(1, 'worker.control.prepare');
      Reflect.set(row.finished!.details!, 'research_only', value);
      await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
    },
  );
  it.each(['worker_exit_code', 'launcher_exit_code'] as const)(
    'requires %s to be the strict integer zero',
    async (key) => {
      for (const value of [true, false, -1, 1, 0.5, '0', -0]) {
        const row = hostRecord(1, 'worker.control.stop');
        Reflect.set(row.finished!.details!, key, value);
        await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
      }
    },
  );
  it.each(actions)(
    'rejects closed-schema, reference and outcome substitutions for %s',
    async (action) => {
      for (const change of [
        'id64',
        'uuid',
        'object-extra',
        'before',
        'after',
        'refs',
        'details-extra',
        'details-kind',
        'old-outcome',
        'other-action',
      ]) {
        const row = hostRecord(1, action),
          f = row.finished!;
        if (change === 'id64') Reflect.set(f.object!, 'id', '2'.repeat(64));
        if (change === 'uuid') Reflect.set(f.object!, 'id', '12345678-1234-4234-8234-123456789012');
        if (change === 'object-extra') Reflect.set(f.object!, 'control_directory', 'PRIVATE_PATH');
        if (change === 'before')
          row.started.before_version = {
            kind: 'archive_manifest',
            id: '2'.repeat(32),
            sha256: 'a'.repeat(64),
          };
        if (change === 'after')
          f.after_version = {
            kind: 'archive_manifest',
            id: '2'.repeat(32),
            sha256: 'a'.repeat(64),
          };
        if (change === 'refs')
          f.source_refs = [
            { kind: 'archive_manifest', id: '2'.repeat(32), sha256: 'a'.repeat(64), bytes: 200 },
          ];
        if (change === 'details-extra') Reflect.set(f.details!, 'result_sha256', 'a'.repeat(64));
        if (change === 'details-kind') Reflect.set(f.details!, 'kind', 'report_prepared');
        if (change === 'old-outcome')
          Reflect.set(f, 'outcome', action === 'worker.control.prepare' ? 'prepared' : 'stopped');
        if (change === 'other-action')
          row.started.action =
            action === 'worker.control.prepare' ? 'worker.control.stop' : 'worker.control.prepare';
        await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
      }
    },
  );
  it.each(actions)(
    'admits only fully empty unconfirmed fallback or started-only %s',
    async (action) => {
      const pending = hostRecord(2, action, true),
        unknown = hostRecord(1, action);
      Object.assign(unknown.finished!, {
        outcome: 'unconfirmed',
        reason: 'SOURCE_OUTCOME_UNCONFIRMED',
        object: null,
        details: null,
        after_version: null,
        source_refs: [],
      });
      const page = await parseHostJournalPage(hostPage(2, [pending, sealHostRecord(unknown)]));
      expect(page.items.map((r) => r.journal_status)).toEqual(['unconfirmed', 'recorded']);
      Reflect.set(unknown.finished!, 'outcome', 'rejected');
      Reflect.set(unknown.finished!, 'reason', 'SOURCE_REJECTED');
      await expect(rowAdmission(unknown)).rejects.toMatchObject(invalid);
    },
  );
  it('does not admit the new object in an old backup family', async () => {
    const row = hostRecord(1, 'backup.create');
    row.finished!.object = { kind: 'worker_control_launch', id: '2'.repeat(32) };
    await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
  });
});

describe('versioned effective monitor configuration', () => {
  it('keeps original v1 summary fields and hashes unchanged', async () => {
    const row = hostRecord(1, 'config.observed_effective');
    expect(row.finished!.details?.kind).toBe('configuration_effective');
    const original = structuredClone(row);
    expect((await rowAdmission(row)).items[0]).toEqual(original);
    expect(row.finished!.details).not.toHaveProperty('summary.intraday_monitor_enabled');
  });

  it('admits v2 monitor configuration only with its exact summary hash', async () => {
    const row = hostRecord(1, 'config.observed_effective');
    const previous = row.finished!.details;
    if (previous?.kind !== 'configuration_effective') throw new Error('fixture');
    const summary = {
      ...previous.summary,
      intraday_monitor_enabled: true,
      intraday_source_fingerprint: 'e'.repeat(64),
    };
    row.finished!.details = { kind: 'configuration_effective_v2', summary };
    row.finished!.after_version!.sha256 = hostHash(summary);
    expect((await rowAdmission(row)).items[0].finished!.details).toEqual(row.finished!.details);
    row.finished!.after_version!.sha256 = 'f'.repeat(64);
    await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
  });

  it.each([1, null, 'true'])(
    'rejects v2 nonboolean enabled=%j and preserves enabled-but-unconfigured facts',
    async (enabled) => {
      const row = hostRecord(1, 'config.observed_effective');
      const previous = row.finished!.details;
      if (previous?.kind !== 'configuration_effective') throw new Error('fixture');
      const summary = {
        ...previous.summary,
        intraday_monitor_enabled: true,
        intraday_source_fingerprint: 'e'.repeat(64),
      };
      Reflect.set(summary, 'intraday_monitor_enabled', enabled);
      row.finished!.details = { kind: 'configuration_effective_v2', summary };
      row.finished!.after_version!.sha256 = hostHash(summary);
      await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
      Reflect.set(summary, 'intraday_monitor_enabled', true);
      Reflect.set(summary, 'intraday_source_fingerprint', null);
      row.finished!.after_version!.sha256 = hostHash(summary);
      expect((await rowAdmission(row)).items[0].finished!.details).toEqual(row.finished!.details);
    },
  );
});
describe('private candidate files retain their own receipt domain and unapproved meaning', () => {
  const candidate = () => hostRecord(1, 'review_candidate.write');
  it('admits a Hash64 candidate and a distinct receipt hash without deriving approval', async () => {
    const row = candidate();
    expect((await rowAdmission(row)).items[0]).toEqual(row);
    expect(row.finished!.object!.id).not.toBe(row.finished!.after_version!.sha256);
    expect(row.finished!.details).toMatchObject({
      scope: 'private_engineering_review_only',
      financial_use: 'not_approved_by_packet',
      derived_business_export: 'not_granted_by_packet',
    });
  });
  it('does not invent an inequality between candidate ID and receipt SHA', async () => {
    const row = candidate(),
      f = row.finished!;
    if (f.details?.kind !== 'review_candidate_written') throw new Error('fixture');
    f.after_version!.sha256 = f.object!.id;
    f.source_refs[0].sha256 = f.object!.id;
    f.details.files.receipt.sha256 = f.object!.id;
    await expect(rowAdmission(row)).resolves.toBeDefined();
  });
  it('admits the exact receipt and aggregate byte limits with no new source read', async () => {
    const row = candidate(),
      f = row.finished!;
    if (f.details?.kind !== 'review_candidate_written') throw new Error('fixture');
    f.details.files.receipt.bytes = f.source_refs[0].bytes = 65536;
    f.details.files.candidate.bytes = 16777216 - 65536 - f.details.files.review.bytes;
    await expect(rowAdmission(row)).resolves.toBeDefined();
  });
  it('normalizes nested source UTC before seal admission without comparing journal clocks', async () => {
    const row = candidate();
    row.started.occurred_at = '2026-10-24T00:00:00.000000+00:00';
    row.started.recorded_at = '2026-10-23T00:00:00.000000+00:00';
    row.finished!.occurred_at = row.finished!.recorded_at = '2026-10-22T00:00:00.000000+00:00';
    const canonical = sealHostRecord(row),
      wire = structuredClone(canonical);
    if (wire.finished!.details?.kind !== 'review_candidate_written') throw new Error('fixture');
    wire.finished!.details.files_verified_at = wire.finished!.details.files_verified_at.replace(
      '+00:00',
      'Z',
    );
    expect((await parseHostJournalPage(hostPage(1, [wire]))).items[0]).toEqual(canonical);
  });
  it('allows only the generic unconfirmed finished shape or started-only observation', async () => {
    for (const outcome of [
      'unconfirmed',
      'rejected',
      'disabled',
      'not_due',
      'candidate_only',
    ] as const) {
      const row = candidate();
      const reason =
        outcome === 'rejected'
          ? 'SOURCE_REJECTED'
          : outcome === 'disabled'
            ? 'SOURCE_DISABLED'
            : outcome === 'not_due'
              ? 'SOURCE_NOT_DUE'
              : outcome === 'candidate_only'
                ? 'SOURCE_RESULT_OBSERVED'
                : 'SOURCE_OUTCOME_UNCONFIRMED';
      Object.assign(row.finished!, {
        outcome,
        reason,
        object: null,
        details: null,
        after_version: null,
        source_refs: [],
      });
      if (outcome === 'unconfirmed') await expect(rowAdmission(row)).resolves.toBeDefined();
      else await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
    }
    const pending = hostRecord(1, 'review_candidate.write', true);
    expect((await parseHostJournalPage(hostPage(1, [pending]))).items[0].journal_status).toBe(
      'unconfirmed',
    );
  });
  it.each([
    'before',
    'http',
    'object-id',
    'object-extra',
    'after-kind',
    'after-id',
    'after-hash',
    'refs-zero',
    'refs-two',
    'ref-kind',
    'ref-id',
    'ref-bytes',
    'ref-limit',
    'candidate-hash',
    'receipt-hash',
    'receipt-length',
    'scope',
    'financial',
    'derived',
    'origin',
    'clock-order',
    'final-clock',
    'fifth-clock',
    'file-name',
    'file-missing',
    'file-extra',
    'bytes-bool',
    'bytes-float',
    'bytes-zero',
    'bytes-overflow',
    'aggregate',
    'path',
    'token',
    'database',
    'payload',
    'unknown-with-facts',
    'wrong-detail',
  ])('rejects fully resealed private candidate %s', async (change) => {
    const row = candidate(),
      f = row.finished!,
      d = f.details;
    if (d?.kind !== 'review_candidate_written') throw new Error('fixture');
    if (change === 'before') row.started.before_version = f.after_version;
    if (change === 'http')
      row.started.actor = { kind: 'authenticated_single_user', channel: 'http' };
    if (change === 'object-id') f.object!.id = 'b'.repeat(32);
    if (change === 'object-extra') Object.assign(f.object!, { output: 'PRIVATE' });
    if (change === 'after-kind') f.after_version!.kind = 'backtest_report';
    if (change === 'after-id') f.after_version!.id = 'a'.repeat(64);
    if (change === 'after-hash') f.after_version!.sha256 = 'a'.repeat(64);
    if (change === 'refs-zero') f.source_refs = [];
    if (change === 'refs-two') f.source_refs.push({ ...f.source_refs[0] });
    if (change === 'ref-kind') f.source_refs[0].kind = 'archive_manifest';
    if (change === 'ref-id') f.source_refs[0].id = 'b'.repeat(32);
    if (change === 'ref-bytes') f.source_refs[0].bytes += 1;
    if (change === 'ref-limit') f.source_refs[0].bytes = d.files.receipt.bytes = 65537;
    if (change === 'candidate-hash') d.files.candidate.sha256 = 'a'.repeat(64);
    if (change === 'receipt-hash') d.files.receipt.sha256 = 'a'.repeat(64);
    if (change === 'receipt-length') d.files.receipt.bytes += 1;
    if (change === 'scope') Object.assign(d, { scope: 'public' });
    if (change === 'financial') Object.assign(d, { financial_use: 'approved' });
    if (change === 'derived') Object.assign(d, { derived_business_export: 'allowed' });
    if (change === 'origin') Object.assign(d, { read_clock_origin: 'recorder' });
    if (change === 'clock-order') d.read_completed_at = '2026-10-25T21:51:52.108134Z';
    if (change === 'final-clock') Object.assign(d, { write_completed_at: d.files_verified_at });
    if (change === 'fifth-clock') Object.assign(d, { receipt_prepared_at: d.files_verified_at });
    if (change === 'file-name') Object.assign(d.files.review, { file: 'review.md' });
    if (change === 'file-missing') Reflect.deleteProperty(d.files, 'review');
    if (change === 'file-extra') Object.assign(d.files, { raw: d.files.candidate });
    if (change === 'bytes-bool') Object.assign(d.files.review, { bytes: true });
    if (change === 'bytes-float') d.files.review.bytes = 1.5;
    if (change === 'bytes-zero') d.files.review.bytes = 0;
    if (change === 'bytes-overflow') d.files.review.bytes = Number.MAX_SAFE_INTEGER + 1;
    if (change === 'aggregate') d.files.candidate.bytes = 16777216;
    if (change === 'path') Object.assign(d, { path: 'PRIVATE' });
    if (change === 'token') Object.assign(d, { view_context: 'PRIVATE' });
    if (change === 'database') Object.assign(d, { database: 'PRIVATE' });
    if (change === 'payload') Object.assign(d, { payload: {} });
    if (change === 'unknown-with-facts')
      Object.assign(f, { outcome: 'unconfirmed', reason: 'SOURCE_OUTCOME_UNCONFIRMED' });
    if (change === 'wrong-detail') f.details = hostRecord().finished!.details;
    await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
  });
  it.each([
    'backup.create',
    'backup.restore',
    'backup.schedule.install',
    'backup.schedule.remove',
  ] as const)(
    'keeps the original %s version ID32 boundary and rejects candidate references',
    async (action) => {
      const row = hostRecord(1, action),
        original = row.finished!.after_version!;
      row.started.before_version = { ...original, id: 'b'.repeat(64) };
      await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
      row.started.before_version = null;
      row.finished!.source_refs = candidate().finished!.source_refs;
      row.finished!.after_version = candidate().finished!.after_version;
      await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
    },
  );
});
describe('original schedule-run receipts without inferred retention or recorder-clock order', () => {
  it.each(['created', 'not_due', 'rejected', 'unconfirmed'] as const)(
    'admits known %s with both raw receipt references and its own source interval',
    async (status) => {
      const row = hostScheduleRunRecord(status);
      expect((await rowAdmission(row)).items[0]).toEqual(row);
      expect(row.started.before_version).toBeNull();
      expect(row.finished!.source_refs.map((ref) => ref.kind)).toEqual([
        'schedule_run_started',
        'schedule_run_result',
      ]);
      expect(row.finished!.details).toMatchObject({
        status,
        started_at: '2026-10-27T05:00:00.000001+00:00',
      });
      expect(row.finished!.occurred_at < '2026-10-27T05:00:00').toBe(true);
    },
  );
  it('retains an original archive while the run outcome remains unconfirmed', async () => {
    const row = hostScheduleRunRecord('unconfirmed', true);
    expect((await rowAdmission(row)).items[0]).toEqual(row);
    expect(row.finished!.details).toMatchObject({ archive: { verification: 'toc_only' } });
  });
  it('admits the original 64KiB receipt bound without expanding it', async () => {
    const row = hostScheduleRunRecord();
    for (const ref of row.finished!.source_refs) ref.bytes = 65536;
    await expect(rowAdmission(row)).resolves.toBeDefined();
  });
  it('admits only unconfirmed fallback without a known run or source references', async () => {
    for (const outcome of ['unconfirmed', 'rejected', 'not_due', 'created'] as const) {
      const row = hostScheduleRunRecord(outcome);
      Object.assign(row.finished!, {
        object: null,
        details: null,
        after_version: null,
        source_refs: [],
      });
      if (outcome === 'unconfirmed') await expect(rowAdmission(row)).resolves.toBeDefined();
      else await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
    }
    const started = hostRecord(1, 'backup.schedule.run', true);
    expect((await parseHostJournalPage(hostPage(1, [started]))).items[0].journal_status).toBe(
      'unconfirmed',
    );
  });
  it('normalizes all nested source UTC spellings before verifying original seals', async () => {
    const row = hostScheduleRunRecord(),
      wire = structuredClone(row);
    const detail = wire.finished!.details;
    if (detail?.kind !== 'schedule_run_observed') throw new Error('fixture');
    detail.started_at = detail.started_at.replace('+00:00', 'Z');
    detail.finished_at = detail.finished_at.replace('+00:00', 'Z');
    detail.archive!.completed_at = detail.archive!.completed_at.replace('+00:00', 'Z');
    expect((await parseHostJournalPage(hostPage(1, [wire]))).items[0]).toEqual(row);
  });
  it.each([
    'before',
    'after-kind',
    'after-hash',
    'after-null',
    'ref-order',
    'ref-missing',
    'ref-extra',
    'ref-id',
    'ref-hash',
    'ref-bytes',
    'ref-oversize',
    'plan-id',
    'object-extra',
    'details-null',
    'status',
    'retention',
    'removed-count',
    'path',
    'start-after-finish',
    'archive-before-start',
    'archive-after-finish',
    'archive-verification',
    'archive-id',
    'archive-null',
    'boolean-clock',
    'array-status',
    'http-actor',
  ])('rejects a fully resealed run with %s', async (change) => {
    const row = hostScheduleRunRecord(),
      f = row.finished!,
      d = f.details;
    if (d?.kind !== 'schedule_run_observed') throw new Error('fixture');
    if (change === 'before') row.started.before_version = f.after_version;
    if (change === 'after-kind') f.after_version!.kind = 'schedule_install_receipt';
    if (change === 'after-hash') f.after_version!.sha256 = 'a'.repeat(64);
    if (change === 'after-null') f.after_version = null;
    if (change === 'ref-order') f.source_refs.reverse();
    if (change === 'ref-missing') f.source_refs.pop();
    if (change === 'ref-extra') f.source_refs.push({ ...f.source_refs[0] });
    if (change === 'ref-id') f.source_refs[0].id = 'a'.repeat(32);
    if (change === 'ref-hash') f.source_refs[1].sha256 = 'a'.repeat(64);
    if (change === 'ref-bytes') Object.assign(f.source_refs[0], { bytes: true });
    if (change === 'ref-oversize') f.source_refs[0].bytes = 65537;
    if (change === 'plan-id') Object.assign(f.object!, { plan_id: 'bad' });
    if (change === 'object-extra') Object.assign(f.object!, { root: 'private' });
    if (change === 'details-null') f.details = null;
    if (change === 'status') d.status = 'not_due';
    if (change === 'retention') Object.assign(d, { retention: 'confirmed' });
    if (change === 'removed-count') Object.assign(d, { removed_count: 0 });
    if (change === 'path') Object.assign(d, { path: 'private' });
    if (change === 'start-after-finish') d.started_at = '2026-10-27T05:00:03Z';
    if (change === 'archive-before-start') d.archive!.completed_at = '2026-10-27T05:00:00Z';
    if (change === 'archive-after-finish') d.archive!.completed_at = '2026-10-27T05:00:03Z';
    if (change === 'archive-verification') Object.assign(d.archive!, { verification: 'restored' });
    if (change === 'archive-id') d.archive!.id = 'a'.repeat(64);
    if (change === 'archive-null') d.archive = null;
    if (change === 'boolean-clock') Object.assign(d, { started_at: true });
    if (change === 'array-status') Object.assign(d, { status: ['created'] });
    if (change === 'http-actor')
      row.started.actor = { kind: 'unauthenticated_request', channel: 'http' };
    await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
  });
  it.each(['not_due', 'rejected'] as const)('rejects an archive attached to %s', async (status) => {
    await expect(rowAdmission(hostScheduleRunRecord(status, true))).rejects.toMatchObject(invalid);
  });
  it.each(['backup.create', 'backup.schedule.install', 'backup.schedule.remove'] as const)(
    'does not widen %s to admit run-only non-success details',
    async (action) => {
      const row = hostRecord(1, action);
      Object.assign(row.finished!, {
        outcome: 'unconfirmed',
        reason: 'SOURCE_OUTCOME_UNCONFIRMED',
        details: hostScheduleRunRecord('unconfirmed').finished!.details,
      });
      await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
    },
  );
});
describe('closed host observations and original result references', () => {
  it.each([
    'prediction.prepare_export',
    'account.prepare_export',
    'comparison.prepare_export',
  ] as const)(
    'keeps %s HTTP-only with no invented version or source-file reference',
    async (action) => {
      for (const change of ['before', 'after', 'source', 'actor', 'wrong-object']) {
        const row = hostRecord(1, action);
        const ref = {
          kind: 'backtest_report' as const,
          id: 'b'.repeat(64),
          sha256: 'b'.repeat(64),
        };
        if (change === 'before') row.started.before_version = ref;
        if (change === 'after') row.finished!.after_version = ref;
        if (change === 'source')
          row.finished!.source_refs = [
            { kind: 'archive_manifest', id: '2'.repeat(32), sha256: 'c'.repeat(64), bytes: 1 },
          ];
        if (change === 'actor') row.started.actor = { kind: 'local_program', channel: 'cli' };
        if (change === 'wrong-object') row.finished!.object = hostRecord().finished!.object;
        await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
      }
    },
  );
  it.each([
    ['prediction.prepare_export', 'evaluation', { id: 'e'.repeat(64), version: true }],
    ['prediction.prepare_export', 'context_sha256', 'raw-private-token'],
    ['prediction.prepare_export', 'prediction_kind', ['formal']],
    ['prediction.prepare_export', 'config_hash', 'c'.repeat(63)],
    ['account.prepare_export', 'data_mode', 'real'],
    ['account.prepare_export', 'revision', -1],
    ['account.prepare_export', 'revision', true],
    ['account.prepare_export', 'binding_hash', 'invalid'],
    ['comparison.prepare_export', 'pair_id', 'c'.repeat(32)],
    ['comparison.prepare_export', 'start_at', '2026-10-29T04:00:00Z'],
    ['comparison.prepare_export', 'published_at', '2026-02-30T04:00:00Z'],
  ] as const)('rejects fully resealed %s object %s', async (action, key, value) => {
    const row = hostRecord(1, action);
    Object.assign(row.finished!.object!, { [key]: value });
    await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
  });
  it('normalizes new object clocks but never invents a known/published/application clock order', async () => {
    const row = hostRecord(1, 'comparison.prepare_export');
    const wire = structuredClone(row);
    if (wire.finished!.object?.kind !== 'comparison_report') throw new Error('fixture');
    wire.finished!.object.start_at = wire.finished!.object.start_at.replace('+00:00', 'Z');
    expect((await parseHostJournalPage(hostPage(1, [wire]))).items[0]).toEqual(row);
    expect(row.finished!.object).toMatchObject({
      known_at: '2026-10-26T04:00:00.000000+00:00',
      published_at: '2026-10-25T04:00:00.000000+00:00',
    });
    const prediction = hostRecord(1, 'prediction.prepare_export');
    if (prediction.finished!.object?.kind !== 'prediction_export') throw new Error('fixture');
    prediction.finished!.object.evaluation = null;
    await expect(rowAdmission(prediction)).resolves.toBeDefined();
  });
  it('rejects old page coverage while retaining the original backtest-only object rule', async () => {
    await expect(
      parseHostJournalPage({
        ...hostPage(),
        coverage: 'managed_configuration_backup_restore_backtest_preparation',
      }),
    ).rejects.toMatchObject(invalid);
    const row = hostRecord();
    row.finished!.object = hostRecord(1, 'prediction.prepare_export').finished!.object;
    row.finished!.after_version = null;
    await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
  });
  it('rejects a fully resealed removal whose result cites the old installation receipt', async () => {
    const row = hostRecord(1, 'backup.schedule.remove');
    row.finished!.after_version!.kind = 'schedule_install_receipt';
    row.finished!.source_refs[0].kind = 'schedule_install_receipt';
    await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
  });
  it('retains installation as a valid original reference before a distinct removal result', async () => {
    const row = hostRecord(1, 'backup.schedule.remove');
    row.started.before_version = {
      kind: 'schedule_install_receipt',
      id: '2'.repeat(32),
      sha256: 'c'.repeat(64),
    };
    const result = await rowAdmission(row);
    expect(result.items[0].started.before_version!.kind).toBe('schedule_install_receipt');
    expect(result.items[0].finished!.after_version!.kind).toBe('schedule_remove_receipt');
  });
  it('normalizes UTC wire spellings before original pair/record hash admission', async () => {
    const row = hostRecord();
    row.started.occurred_at = row.started.occurred_at.replace('+00:00', 'Z');
    row.started.recorded_at = row.started.recorded_at.replace('+00:00', 'Z');
    row.finished!.occurred_at = row.finished!.occurred_at.replace('+00:00', 'Z');
    row.finished!.recorded_at = row.finished!.recorded_at.replace('+00:00', 'Z');
    expect((await parseHostJournalPage(hostPage(1, [row]))).items[0]).toEqual(hostRecord());
  });
  it.each([
    ['backup.create', 'not_due', 'SOURCE_NOT_DUE'],
    ['backup.create', 'disabled', 'SOURCE_DISABLED'],
    ['backup.inspect', 'rejected', 'SOURCE_REJECTED'],
    ['report.prepare_export', 'unconfirmed', 'SOURCE_OUTCOME_UNCONFIRMED'],
  ] as const)(
    'admits original non-success %s/%s with no invented business object',
    async (action, outcome, reason) => {
      const row = hostRecord(1, action);
      Object.assign(row.finished!, {
        object: null,
        after_version: null,
        source_refs: [],
        details: null,
        outcome,
        reason,
      });
      expect((await rowAdmission(row)).items[0].finished!.object).toBeNull();
    },
  );
  it('rejects an action-ineligible non-success even if all hashes are resealed', async () => {
    const row = hostRecord(1, 'config.observed_effective');
    Object.assign(row.finished!, {
      object: null,
      after_version: null,
      source_refs: [],
      details: null,
      outcome: 'disabled',
      reason: 'SOURCE_DISABLED',
    });
    await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
  });
  it.each(HOST_JOURNAL_ACTIONS)('admits typed %s and independent clocks', async (action) => {
    const result = await rowAdmission(hostRecord(1, action));
    expect(result.items[0].started.occurred_at > result.checked_at).toBe(true);
    expect(result.items[0].finished!.recorded_at < result.items[0].started.recorded_at).toBe(true);
  });
  it('keeps started-only unknown distinct from a recorded, business-unconfirmed result', async () => {
    const pending = hostRecord(2, 'backup.create', true),
      unknown = hostRecord(1, 'backup.create');
    Object.assign(unknown.finished!, {
      outcome: 'unconfirmed',
      reason: 'SOURCE_OUTCOME_UNCONFIRMED',
      object: null,
      after_version: null,
      source_refs: [],
      details: null,
    });
    const page = await parseHostJournalPage(hostPage(2, [pending, sealHostRecord(unknown)]));
    expect(page.items.map((r) => r.journal_status)).toEqual(['unconfirmed', 'recorded']);
  });
  it('admits exact latest20 of1000 with an opaque server full-root commitment, not fake client completeness', async () => {
    expect((await parseHostJournalPage(hostPage(1000))).items).toHaveLength(20);
    expect((await parseHostJournalPage(hostPage(0))).member_count).toBe(0);
    expect((await parseHostJournalPage(disabledHostPage())).member_count).toBeNull();
  });
  it.each([
    ['before_version', { kind: 'backtest_report', id: 'a'.repeat(64), sha256: 'b'.repeat(64) }],
    ['action', ['report.prepare_export']],
    [
      'context',
      {
        api_instance_id: null,
        schema_revision: null,
        source_fingerprint: null,
        access_policy_fingerprint: null,
        password: 'private',
      },
    ],
    ['actor', { kind: 'local_program', channel: 'http' }],
    ['object', { kind: 'operation_attempt', id: 'f'.repeat(32) }],
  ])('rejects resealed started %s shape or immutable binding', async (key, value) => {
    const row = hostRecord();
    Object.assign(row.started, { [key]: value });
    await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
  });
  it.each([
    [
      'object',
      {
        kind: 'backtest_report',
        id: 'x'.repeat(64),
        release_id: '12345678-1234-4234-8234-123456789012',
        run_id: '12345678-1234-4234-8234-123456789012',
      },
    ],
    ['object', null],
    ['outcome', 'created'],
    ['reason', 'SOURCE_DISABLED'],
    ['details', { kind: 'report_prepared', format: 'xml', bytes: 1, sha256: 'a'.repeat(64) }],
    ['after_version', { kind: 'backtest_report', id: 'c'.repeat(64), sha256: 'c'.repeat(64) }],
    [
      'source_refs',
      [{ kind: 'archive_manifest', id: '2'.repeat(32), sha256: 'a'.repeat(64), bytes: 10 }],
    ],
    ['occurrence_id', 'f'.repeat(32)],
    ['root_id', 'f'.repeat(32)],
  ])('rejects resealed finished %s', async (key, value) => {
    const row = hostRecord();
    Object.assign(row.finished!, { [key]: value });
    await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
  });
  it('rejects a stale started hash even with a freshly resealed outer record', async () => {
    const row = hostRecord();
    row.finished!.started_sha256 = 'a'.repeat(64);
    const payload = { ...row };
    Reflect.deleteProperty(payload, 'id');
    row.id = hostHash(payload);
    await expect(parseHostJournalPage(hostPage(1, [row]))).rejects.toMatchObject(invalid);
  });
  it('rejects both altered outer seals and action-specific reference hashes', async () => {
    const row = hostRecord(1, 'config.observed_effective');
    row.finished!.after_version!.sha256 = 'a'.repeat(64);
    await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
    const outer = hostRecord();
    outer.id = '0'.repeat(64);
    await expect(parseHostJournalPage(hostPage(1, [outer]))).rejects.toMatchObject(invalid);
  });
  it.each(['backup.create', 'backup.restore', 'backup.schedule.plan'] as const)(
    'rejects detail/receipt inconsistency for %s',
    async (action) => {
      const row = hostRecord(1, action),
        f = row.finished!;
      if (f.details?.kind === 'backup_created') f.details.removed_count = 0;
      if (f.details?.kind === 'restore_verified') Object.assign(f.details, { target_retained: 1 });
      if (f.details?.kind === 'schedule_planned')
        f.details.safe_projection.plan_id = 'e'.repeat(32);
      await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
    },
  );
  it('rejects source-reference duplicates, foreign object IDs and unmatched after receipts', async () => {
    for (const change of ['duplicate', 'foreign', 'digest']) {
      const row = hostRecord(1, 'backup.create');
      if (change === 'duplicate')
        row.finished!.source_refs.push({ ...row.finished!.source_refs[0] });
      else if (change === 'foreign') row.finished!.source_refs[0].id = 'e'.repeat(32);
      else row.finished!.after_version!.sha256 = 'e'.repeat(64);
      await expect(rowAdmission(row)).rejects.toMatchObject(invalid);
    }
  });
  it.each([
    ['scope', 'fixture'],
    ['member_count', true],
    ['member_count', 1001],
    ['member_count', -0],
    ['member_count', 19],
    ['verification', 'not_read'],
    ['reason_code', 'HOST_JOURNAL_UNCONFIRMED'],
    ['root_id', 'e'.repeat(32)],
    ['secret_path', 'C:/private'],
  ])('rejects a false full-root page %s', async (key, value) => {
    await expect(parseHostJournalPage({ ...hostPage(), [key]: value })).rejects.toMatchObject(
      invalid,
    );
  });
  it('rejects duplicate/reordered/tampered records without assuming wall-clock chronology', async () => {
    const page = hostPage(2);
    page.items.reverse();
    await expect(parseHostJournalPage(page)).rejects.toMatchObject(invalid);
    page.items = [hostRecord(2), hostRecord(2)];
    await expect(parseHostJournalPage(page)).rejects.toMatchObject(invalid);
  });
  it('does not admit fabricated zero membership for disabled/unconfirmed', async () => {
    await expect(
      parseHostJournalPage({ ...disabledHostPage(), member_count: 0 }),
    ).rejects.toMatchObject(invalid);
    await expect(
      parseHostJournalPage({
        ...disabledHostPage(),
        state: 'unconfirmed',
        reason_code: 'HOST_JOURNAL_CAPACITY',
      }),
    ).resolves.toMatchObject({ state: 'unconfirmed', items: [] });
  });
  it.each([
    '2026-02-30T04:00:00Z',
    '0000-10-27T04:00:00Z',
    '2026-10-27T24:00:00Z',
    '2026-10-27T04:00:00+08:00',
    '2026-10-27T04:00:00.0000001Z',
  ])('rejects invalid UTC %s', (value) => expect(() => hostJournalUtc(value)).toThrow());
});
describe('one fixed normal GET, access/body ownership and strict wire input', () => {
  it('uses exactly the no-query read and no business side effect', async () => {
    const fetcher = vi.fn().mockResolvedValue(hostResponse());
    vi.stubGlobal('fetch', fetcher);
    const controller = new AbortController();
    await getHostJournal(controller.signal);
    expect(fetcher).toHaveBeenCalledExactlyOnceWith('/api/v1/system/host-journal', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal: controller.signal,
    });
  });
  it.each([401, 403, 404, 500])(
    'clears non-success %s without consuming private error text',
    async (status) => {
      const response = hostResponse({ private: 'unretained' }, status),
        text = vi.spyOn(response, 'text');
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(getHostJournal()).rejects.toMatchObject({
        code: status < 500 ? 'WITHDRAWN' : 'UNAVAILABLE',
      });
      expect(text).not.toHaveBeenCalled();
    },
  );
  it('admits only the closed, static capacity503 and retains no error body', async () => {
    const value = {
      detail: {
        code: 'HOST_JOURNAL_CAPACITY',
        message:
          '本机目录超过1000次操作的完整读取上限，当前列表未确认；请保留原件并使用新的记录目录。',
      },
    };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(hostResponse(value, 503)));
    await expect(getHostJournal()).rejects.toMatchObject({ code: 'CAPACITY', message: 'CAPACITY' });
    expect(fetch).toHaveBeenCalledOnce();
  });
  it.each(['unknown', 'message', 'extra', 'duplicate', 'bad-headers', 'too-large'])(
    'does not echo or admit a %s capacity-like503',
    async (kind) => {
      const value = {
        detail: {
          code: 'HOST_JOURNAL_CAPACITY',
          message:
            '本机目录超过1000次操作的完整读取上限，当前列表未确认；请保留原件并使用新的记录目录。',
        },
      };
      if (kind === 'unknown') value.detail.code = 'PRIVATE_PROVIDER_CODE';
      if (kind === 'message') value.detail.message = 'private source path';
      if (kind === 'extra') Object.assign(value.detail, { path: 'private source path' });
      const response = hostResponse(value, 503);
      if (kind === 'duplicate')
        vi.spyOn(response, 'text').mockResolvedValue(
          JSON.stringify(value).replace('"code":', '"code":"HOST_JOURNAL_CAPACITY","code":'),
        );
      if (kind === 'bad-headers') response.headers.set('x-content-type-options', 'bad');
      if (kind === 'too-large')
        vi.spyOn(response, 'text').mockResolvedValue(JSON.stringify(value) + ' '.repeat(4096));
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(getHostJournal()).rejects.toMatchObject({
        code: 'UNAVAILABLE',
        message: 'UNAVAILABLE',
      });
    },
  );
  it.each([
    ['content-type', 'text/plain'],
    ['cache-control', 'public'],
    ['x-content-type-options', 'bad'],
    ['content-length', '1048577'],
    ['content-length', '01'],
  ])('rejects bad transport %s', async (key, value) => {
    const response = hostResponse();
    response.headers.set(key, value);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    await expect(getHostJournal()).rejects.toMatchObject(invalid);
  });
  it.each(['duplicate', 'fraction', 'exponent', 'negative-zero', 'oversize'])(
    'rejects %s wire input',
    async (kind) => {
      let raw = JSON.stringify(hostPage(0));
      if (kind === 'duplicate')
        raw = raw.replace('"scope":"host"', '"scope":"host","scope":"host"');
      if (kind === 'fraction') raw = raw.replace('"member_count":0', '"member_count":0.0');
      if (kind === 'exponent') raw = raw.replace('"member_count":0', '"member_count":0e0');
      if (kind === 'negative-zero') raw = raw.replace('"member_count":0', '"member_count":-0');
      if (kind === 'oversize') raw += ' '.repeat(1048576);
      const response = hostResponse();
      vi.spyOn(response, 'text').mockResolvedValue(raw);
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(getHostJournal()).rejects.toMatchObject(invalid);
    },
  );
  it('does not admit a late body after the original signal or authenticated lease ends', async () => {
    for (const access of [false, true]) {
      configureApiAccess(access);
      const lease = access
        ? admitApiAccess('a'.repeat(64), performance.now() + 60000, vi.fn())
        : null;
      const response = hostResponse();
      const gate = pendingHostResponse();
      vi.spyOn(response, 'text').mockImplementation(async () => {
        await gate.promise;
        return JSON.stringify(hostPage());
      });
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      const controller = new AbortController(),
        pending = getHostJournal(controller.signal);
      await Promise.resolve();
      await Promise.resolve();
      if (lease) retireApiAccess(lease);
      else controller.abort();
      gate.resolve(hostResponse());
      await expect(pending).rejects.toMatchObject(
        lease ? { code: 'WITHDRAWN' } : { name: 'AbortError' },
      );
    }
  });
});
