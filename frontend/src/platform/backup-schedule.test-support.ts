// Closed synthetic public DTOs for offline tests, never imported by the application.
import type { BackupScheduleStatus } from './backup-schedule-api';

export function backupScheduleFixture(): Extract<BackupScheduleStatus, { state: 'available' }> {
  return {
    contract: 'local-backup-schedule-status/v2',
    checked_at: '2026-10-24T19:00:00.123456Z',
    state: 'available',
    reason_code: null,
    plan: {
      id: 'a'.repeat(32),
      created_at: '2026-10-23T10:00:00+00:00',
      task_state: 'ready',
      next_run_at: '2026-10-25T19:00:00Z',
      local_time: '03:00',
      timezone: 'Asia/Shanghai',
      session_required: true,
      retention_days: 30,
      host_journal_binding: 'disabled',
    },
    last_run: {
      id: 'b'.repeat(32),
      started_at: '2026-10-24T18:59:00.123455Z',
      finished_at: '2026-10-24T18:59:10.123456Z',
      status: 'created',
      reason_code: null,
      backup_id: 'c'.repeat(32),
    },
    last_archive: {
      id: 'c'.repeat(32),
      completed_at: '2026-10-24T18:59:10.123456Z',
      verification: 'toc_only',
    },
  };
}
export function backupScheduleResponse(
  value: unknown = backupScheduleFixture(),
  headers: HeadersInit = {},
) {
  const envelope = new Headers({ 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
  new Headers(headers).forEach((value, key) => envelope.set(key, value));
  return new Response(JSON.stringify(value), {
    headers: envelope,
  });
}
