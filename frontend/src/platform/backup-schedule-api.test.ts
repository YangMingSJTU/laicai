import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  BackupScheduleError,
  getBackupScheduleStatus,
  parseBackupScheduleStatus,
} from './backup-schedule-api';
import { backupScheduleFixture, backupScheduleResponse } from './backup-schedule.test-support';

const originalFetch = globalThis.fetch;
afterEach(() => {
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
const parse = parseBackupScheduleStatus;
const raw = (text: string, headers: HeadersInit = {}) =>
  new Response(text, { headers: backupScheduleResponse(undefined, headers).headers });

describe('closed backup schedule status admission', () => {
  it.each(['disabled', 'configured', 'unconfirmed'] as const)(
    'admits only frozen journal binding %s in the v2 plan',
    (host_journal_binding) => {
      const value = backupScheduleFixture();
      value.plan.host_journal_binding = host_journal_binding;
      expect(parse(value)).toEqual(value);
      expect(value.contract).toBe('local-backup-schedule-status/v2');
    },
  );
  it.each([null, true, false, ['configured'], 'enabled', '', { state: 'configured' }])(
    'rejects unsupported journal binding %j',
    (host_journal_binding) => {
      const value = backupScheduleFixture();
      Object.assign(value.plan, { host_journal_binding });
      expect(() => parse(value)).toThrow('INVALID_RESPONSE');
    },
  );
  it.each(['host_journal_root', 'root_id', 'path'])(
    'rejects private plan binding field %s',
    (key) => {
      const value = backupScheduleFixture();
      Object.assign(value.plan, { [key]: 'PRIVATE' });
      expect(() => parse(value)).toThrow('INVALID_RESPONSE');
    },
  );
  it('preserves original UTC text and detaches each admitted record', () => {
    const input = backupScheduleFixture();
    const value = parse(input);
    expect(value).toEqual(input);
    input.plan.id = 'd'.repeat(32);
    input.last_run!.backup_id = 'e'.repeat(32);
    input.last_archive!.id = 'f'.repeat(32);
    expect(value).toEqual(backupScheduleFixture());
  });
  it.each(['absent', 'ready', 'running', 'disabled', 'queued', 'mismatch', 'unavailable'] as const)(
    'admits actual task state %s without upgrading it to success',
    (state) => {
      const value = backupScheduleFixture();
      value.plan.task_state = state;
      if (!['ready', 'queued'].includes(state)) value.plan.next_run_at = null;
      expect(parse(value)).toEqual(value);
    },
  );
  it.each(['running', 'created', 'not_due', 'rejected', 'unconfirmed'] as const)(
    'keeps run outcome %s distinct from the older archive',
    (status) => {
      const value = backupScheduleFixture();
      const run = value.last_run!;
      run.status = status;
      run.backup_id = status === 'created' ? 'd'.repeat(32) : null;
      run.reason_code =
        status === 'rejected'
          ? 'SCHEDULE_RUN_REJECTED'
          : status === 'unconfirmed'
            ? 'SCHEDULE_OUTCOME_UNCONFIRMED'
            : null;
      if (status === 'running') run.finished_at = null;
      expect(parse(value)).toEqual(value);
    },
  );
  it('accepts absent run/archive and a retained archive predating the current plan', () => {
    const value = backupScheduleFixture();
    value.last_run = null;
    value.last_archive!.completed_at = '2026-10-22T00:00:00Z';
    expect(parse(value)).toEqual(value);
    value.last_archive = null;
    expect(parse(value)).toEqual(value);
  });
  it('accepts an interrupted unconfirmed attempt with no ending receipt without calling it running', () => {
    const value = backupScheduleFixture();
    Object.assign(value.last_run!, {
      status: 'unconfirmed',
      finished_at: null,
      backup_id: null,
      reason_code: 'SCHEDULE_OUTCOME_UNCONFIRMED',
    });
    expect(parse(value)).toEqual(value);
  });
  it.each(['2026-10-26T19:00:00Z', '2026-10-24T18:00:00.123456+00:00', null])(
    'retains actual next time %s without manufacturing a future due date',
    (next) => {
      for (const task of ['ready', 'queued'] as const) {
        const value = backupScheduleFixture();
        value.plan.task_state = task;
        value.plan.next_run_at = next;
        expect(parse(value)).toEqual(value);
      }
    },
  );
  it.each([
    'SCHEDULE_UNAVAILABLE',
    'SCHEDULE_INVALID',
    'SCHEDULE_TARGET_CHANGED',
    'SCHEDULE_UNSUPPORTED',
  ] as const)(
    'admits closed unavailable reason %s with no retained private records',
    (reason_code) => {
      const value = {
        ...backupScheduleFixture(),
        state: 'unavailable',
        reason_code,
        plan: null,
        last_run: null,
        last_archive: null,
      };
      expect(parse(value)).toEqual(value);
    },
  );
  it('admits an unconfigured state without pretending there is a scheduled time', () => {
    const value = {
      ...backupScheduleFixture(),
      state: 'unconfigured',
      plan: null,
      last_run: null,
      last_archive: null,
    };
    expect(parse(value)).toEqual(value);
  });
  it.each([null, [], true, 17, 'available'])('rejects nonobjects %j', (value) =>
    expect(() => parse(value)).toThrow(BackupScheduleError),
  );
  it.each(Object.keys(backupScheduleFixture()))('requires top field %s', (key) => {
    const value: Record<string, unknown> = backupScheduleFixture();
    delete value[key];
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
  it.each(['plan', 'last_run', 'last_archive'] as const)(
    'rejects missing, extra and inherited %s fields',
    (key) => {
      const original = backupScheduleFixture();
      for (const field of Object.keys(original[key]!)) {
        const value = structuredClone(original);
        delete (value[key] as Record<string, unknown>)[field];
        expect(() => parse(value)).toThrow('INVALID_RESPONSE');
      }
      const value = structuredClone(original);
      Object.assign(value[key]!, { path: 'PRIVATE' });
      expect(() => parse(value)).toThrow('INVALID_RESPONSE');
      const inherited = structuredClone(original);
      inherited[key] = Object.assign(Object.create({ private: 'PRIVATE' }), original[key]);
      expect(() => parse(inherited)).toThrow('INVALID_RESPONSE');
    },
  );
  it.each([
    ['contract', 'local-backup-schedule-status/v1'],
    ['state', 'ready'],
    ['reason_code', 'SCHEDULE_INVALID'],
    ['plan', null],
    ['checked_at', '2026-10-25T03:00:00+08:00'],
  ])('rejects invalid top %s', (key, replacement) => {
    expect(() => parse({ ...backupScheduleFixture(), [key]: replacement })).toThrow();
  });
  it.each(['unconfigured', 'unavailable'])(
    'clears all evidence for %s and validates reason mapping',
    (state) => {
      const value = {
        ...backupScheduleFixture(),
        state,
        reason_code: state === 'unavailable' ? 'SCHEDULE_UNAVAILABLE' : null,
      };
      expect(() => parse(value)).toThrow();
      const cleared = { ...value, plan: null, last_run: null, last_archive: null };
      expect(() =>
        parse({ ...cleared, reason_code: state === 'unavailable' ? null : 'SCHEDULE_UNAVAILABLE' }),
      ).toThrow();
      expect(() => parse({ ...cleared, reason_code: 'PRIVATE_ERROR' })).toThrow();
    },
  );
  it.each([
    ['id', 'A'.repeat(32)],
    ['id', 'a'.repeat(31)],
    ['id', 'a'.repeat(32) + '\n'],
    ['task_state', 'completed'],
    ['local_time', '03:01'],
    ['timezone', 'UTC'],
    ['session_required', false],
    ['session_required', 1],
    ['retention_days', 31],
    ['retention_days', '30'],
    ['next_run_at', 'tomorrow'],
    ['created_at', '2026-10-24T19:00:00.123457Z'],
  ])('rejects invalid plan %s = %j', (key, replacement) => {
    const value = backupScheduleFixture();
    Object.assign(value.plan, { [key]: replacement });
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
  it.each(['absent', 'running', 'disabled', 'mismatch', 'unavailable'] as const)(
    'rejects invented next time for %s',
    (state) => {
      const value = backupScheduleFixture();
      value.plan.task_state = state;
      expect(() => parse(value)).toThrow();
    },
  );
  it.each([
    ['status', 'succeeded'],
    ['reason_code', 'SCHEDULE_RUN_REJECTED'],
    ['backup_id', null],
    ['backup_id', true],
    ['started_at', '2026-10-24T19:00:00.123457Z'],
    ['finished_at', null],
    ['finished_at', '2026-10-24T18:59:00.123454Z'],
    ['finished_at', '2026-10-24T19:00:00.123457Z'],
  ])('rejects contradictory run %s', (key, replacement) => {
    const value = backupScheduleFixture();
    Object.assign(value.last_run!, { [key]: replacement });
    expect(() => parse(value)).toThrow();
  });
  it.each(['running', 'not_due', 'rejected', 'unconfirmed'] as const)(
    'requires closed reason/finish/backup mapping for %s',
    (status) => {
      const value = backupScheduleFixture();
      value.last_run!.status = status;
      expect(() => parse(value)).toThrow();
      value.last_run!.backup_id = null;
      value.last_run!.reason_code =
        status === 'rejected'
          ? 'SCHEDULE_RUN_REJECTED'
          : status === 'unconfirmed'
            ? 'SCHEDULE_OUTCOME_UNCONFIRMED'
            : null;
      value.last_run!.finished_at = status === 'running' ? null : value.last_run!.finished_at;
      expect(parse(value)).toEqual(value);
    },
  );
  it.each([
    '2026-02-30T01:00:00Z',
    '0000-01-01T00:00:00Z',
    '2026-10-24T19:00:00',
    '2026-10-24T19:00:00-00:00',
    '2026-10-24T19:00:60Z',
    '2026-10-24T19:00:00.1234567Z',
    ' 2026-10-24T19:00:00Z',
    '2026-10-24T19:00:00Z\n',
  ])('rejects invalid UTC evidence %s', (clock) => {
    const value = backupScheduleFixture();
    value.checked_at = clock;
    expect(() => parse(value)).toThrow();
  });
  it('rejects stronger archive verification claims and future microsecond clocks', () => {
    const value = backupScheduleFixture();
    Object.assign(value.last_archive!, { verification: 'restored_verified' });
    expect(() => parse(value)).toThrow();
    value.last_archive!.verification = 'toc_only';
    value.last_archive!.completed_at = '2026-10-24T19:00:00.123457Z';
    expect(() => parse(value)).toThrow();
    value.last_archive!.completed_at = value.checked_at;
    expect(parse(value)).toEqual(value);
  });
});

describe('button-only bounded backup schedule GET', () => {
  it('uses only the unscope GET, no-store, JSON and redirect rejection', async () => {
    const fetcher = vi.fn().mockResolvedValue(backupScheduleResponse());
    vi.stubGlobal('fetch', fetcher);
    const controller = new AbortController();
    expect(await getBackupScheduleStatus(controller.signal)).toEqual(backupScheduleFixture());
    expect(fetcher).toHaveBeenCalledExactlyOnceWith('/api/v1/backup-schedule', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal: controller.signal,
    });
  });
  it.each([301, 302, 401, 403, 404, 500, 503])(
    'rejects HTTP %s without reading private errors or falling back',
    async (status) => {
      const response = new Response('PRIVATE', { status });
      const read = vi.spyOn(response, 'text');
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(getBackupScheduleStatus()).rejects.toMatchObject({
        code: status === 403 ? 'FORBIDDEN' : 'UNAVAILABLE',
      });
      expect(read).not.toHaveBeenCalled();
    },
  );
  const invalidHeaders: Record<string, string>[] = [
    { 'Content-Type': 'text/html' },
    { 'Content-Type': 'application/jsonp' },
    { 'Cache-Control': '' },
    { 'Cache-Control': 'max-age=60' },
    { 'Content-Length': '01' },
    { 'Content-Length': '65537' },
    { 'Content-Length': '1' },
  ];
  it.each(invalidHeaders)('rejects invalid envelope %j', async (headers) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backupScheduleResponse(undefined, headers)));
    await expect(getBackupScheduleStatus()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('rejects a followed redirect and accepts combined no-store directives', async () => {
    const response = backupScheduleResponse();
    Object.defineProperty(response, 'redirected', { value: true });
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(response)
        .mockResolvedValueOnce(
          backupScheduleResponse(undefined, { 'Cache-Control': 'private, no-store' }),
        ),
    );
    await expect(getBackupScheduleStatus()).rejects.toThrow('INVALID_RESPONSE');
    await expect(getBackupScheduleStatus()).resolves.toEqual(backupScheduleFixture());
  });
  it.each([
    'duplicate',
    'escaped-duplicate',
    'nested-duplicate',
    'decimal',
    'exponent',
    'nonfinite',
    'bom',
    'malformed',
  ])('rejects raw %s rather than accepting JSON last-write-wins', async (kind) => {
    let text = JSON.stringify(backupScheduleFixture());
    if (kind === 'duplicate')
      text = text.replace('"state":"available"', '"state":"unconfigured","state":"available"');
    if (kind === 'escaped-duplicate')
      text = text.replace('"id":', '"i\\u0064":"' + 'f'.repeat(32) + '","id":');
    if (kind === 'nested-duplicate')
      text = text.replace('"retention_days":30', '"retention_days":1,"retention_days":30');
    if (kind === 'decimal') text = text.replace('"retention_days":30', '"retention_days":30.0');
    if (kind === 'exponent') text = text.replace('"retention_days":30', '"retention_days":3e1');
    if (kind === 'nonfinite') text = text.replace('"retention_days":30', '"retention_days":30e999');
    if (kind === 'bom') text = '\uFEFF' + text;
    if (kind === 'malformed') text = 'PRIVATE not json';
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(raw(text)));
    await expect(getBackupScheduleStatus()).rejects.toThrow('INVALID_RESPONSE');
  });
  it('enforces the inclusive 64KiB byte boundary before decoding', async () => {
    const text = JSON.stringify(backupScheduleFixture());
    const limit = text + ' '.repeat(65536 - new TextEncoder().encode(text).byteLength);
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(raw(limit, { 'Content-Length': '65536' }))
        .mockResolvedValueOnce(raw(limit + ' ')),
    );
    await expect(getBackupScheduleStatus()).resolves.toEqual(backupScheduleFixture());
    await expect(getBackupScheduleStatus()).rejects.toThrow('INVALID_RESPONSE');
  });
  it('cancels an oversized stream and rejects invalid UTF-8', async () => {
    const cancel = vi.fn();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new Uint8Array(65537));
      },
      cancel,
    });
    const response = new Response(stream, { headers: backupScheduleResponse().headers });
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(response)
        .mockResolvedValueOnce(
          new Response(new Uint8Array([255]).buffer, { headers: backupScheduleResponse().headers }),
        ),
    );
    await expect(getBackupScheduleStatus()).rejects.toThrow('INVALID_RESPONSE');
    expect(cancel).toHaveBeenCalledTimes(1);
    await expect(getBackupScheduleStatus()).rejects.toThrow('INVALID_RESPONSE');
  });
  it('preserves cancellation before fetch and after a noncooperative response', async () => {
    const controller = new AbortController();
    controller.abort();
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(getBackupScheduleStatus(controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetcher).not.toHaveBeenCalled();
    const later = new AbortController();
    fetcher.mockImplementation(async () => {
      later.abort();
      return backupScheduleResponse();
    });
    await expect(getBackupScheduleStatus(later.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
  it('discards arbitrary network exception text', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('PRIVATE-password-path')));
    await expect(getBackupScheduleStatus()).rejects.toMatchObject({
      code: 'UNAVAILABLE',
      message: 'UNAVAILABLE',
    });
  });
});
