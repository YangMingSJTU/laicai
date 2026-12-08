import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BackupScheduleStatus } from './BackupScheduleStatus';
import { backupScheduleFixture, backupScheduleResponse } from './backup-schedule.test-support';

const originalFetch = globalThis.fetch;
afterEach(() => {
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
const check = () => fireEvent.click(screen.getByRole('button', { name: '核对备份状态' }));
function later() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}

describe('independent settings backup status card', () => {
  it.each([
    ['disabled', '计划未配置本机操作登记'],
    ['configured', '计划已冻结本机登记目录配置'],
    ['unconfirmed', '计划的本机登记目录配置未确认'],
  ] as const)(
    'shows frozen journal binding %s only after the status click',
    async (binding, label) => {
      const value = backupScheduleFixture();
      value.plan.host_journal_binding = binding;
      const fetcher = vi.fn().mockResolvedValue(backupScheduleResponse(value));
      vi.stubGlobal('fetch', fetcher);
      render(<BackupScheduleStatus />);
      expect(fetcher).not.toHaveBeenCalled();
      check();
      expect(await screen.findByText(/这里只反映计划冻结的配置/)).toHaveTextContent(label);
      expect(screen.getByText(/这里只反映计划冻结的配置/)).toHaveTextContent(
        '不保证系统任务已运行或本机登记成功',
      );
      fireEvent.click(screen.getByText('查看计划与归档依据'));
      expect(screen.getByText('计划本机登记配置').nextElementSibling).toHaveTextContent(label);
      fireEvent(window, new Event('focus'));
      fireEvent(document, new Event('visibilitychange'));
      expect(fetcher).toHaveBeenCalledOnce();
      expect(fetcher.mock.calls[0][0]).toBe('/api/v1/backup-schedule');
    },
  );
  it('does not read on mount and states the read-only recovery boundary', () => {
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    render(<BackupScheduleStatus />);
    expect(screen.getByRole('status')).toHaveTextContent('尚未核对');
    expect(screen.getByText(/本次未重验归档；恢复另验/)).toBeVisible();
    expect(screen.queryByText('查看计划与归档依据')).not.toBeInTheDocument();
    expect(fetcher).not.toHaveBeenCalled();
  });
  it('shows separate plan, actual next time, old archive and task-report results, with exact evidence inside details', async () => {
    const fetcher = vi.fn().mockResolvedValue(backupScheduleResponse());
    vi.stubGlobal('fetch', fetcher);
    render(<BackupScheduleStatus />);
    check();
    expect(await screen.findByText('已取得计划记录', { exact: true })).toBeVisible();
    expect(screen.getByText('已计划', { exact: true })).toBeVisible();
    expect(screen.getByText('已生成归档（任务报告）')).toBeVisible();
    expect(screen.getByText(/需要当前用户登录/)).toBeVisible();
    const fields = [
      ...screen
        .getByRole('region', { name: '每日备份状态' })
        .querySelectorAll('.backup-schedule-core dt'),
    ].map((item) => item.textContent);
    expect(fields).toEqual(['计划状态', '下次计划', '最近归档记录', '最近一次处理']);
    const details = screen.getByText('查看计划与归档依据').closest('details')!;
    expect(details.open).toBe(false);
    fireEvent.click(within(details).getByText('查看计划与归档依据'));
    expect(within(details).getByText('2026-10-24T19:00:00.123456Z')).toBeVisible();
    expect(within(details).getByText('a'.repeat(32))).toBeVisible();
    expect(within(details).getAllByText('c'.repeat(32))).toHaveLength(2);
    expect(within(details).getByText('toc_only')).toBeVisible();
    expect(screen.queryByText('恢复通过', { exact: true })).not.toBeInTheDocument();
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it.each(['absent', 'running', 'disabled', 'queued', 'mismatch', 'unavailable'] as const)(
    'does not fabricate the next planned time for %s',
    async (state) => {
      const value = backupScheduleFixture();
      value.plan.task_state = state;
      value.plan.next_run_at = null;
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backupScheduleResponse(value)));
      render(<BackupScheduleStatus />);
      check();
      await screen.findByText('已取得计划记录', { exact: true });
      const next = screen.getByText('下次计划').closest('div')!;
      expect(within(next).getByText('—')).toBeVisible();
      expect(next.querySelector('time')).toBeNull();
    },
  );
  it.each(['not_due', 'rejected', 'unconfirmed', 'running'] as const)(
    'preserves outcome %s even when an older archive exists',
    async (status) => {
      const value = backupScheduleFixture();
      value.last_run!.status = status;
      value.last_run!.backup_id = null;
      value.last_run!.started_at = '2026-10-24T18:59:59Z';
      value.last_run!.finished_at = status === 'running' ? null : '2026-10-24T19:00:00Z';
      value.last_run!.reason_code =
        status === 'rejected'
          ? 'SCHEDULE_RUN_REJECTED'
          : status === 'unconfirmed'
            ? 'SCHEDULE_OUTCOME_UNCONFIRMED'
            : null;
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backupScheduleResponse(value)));
      render(<BackupScheduleStatus />);
      check();
      await screen.findByText('已取得计划记录', { exact: true });
      const labels = {
        not_due: '本周期无需新增归档',
        rejected: '本次处理被拒绝',
        unconfirmed: '本次结果未确认',
        running: '处理中（任务报告）',
      };
      expect(screen.getByText(labels[status], { exact: true })).toBeVisible();
      expect(screen.getByText('原任务报告：归档目录已核（toc_only）')).toBeVisible();
      if (status === 'unconfirmed')
        expect(screen.getByRole('alert')).toHaveTextContent('较早的归档记录不能证明这次处理完成');
      if (status === 'rejected')
        expect(screen.getByRole('alert')).toHaveTextContent('未确认生成新的归档');
    },
  );
  it('shows an unconfigured result without an invented plan, archive or install action', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        backupScheduleResponse({
          ...backupScheduleFixture(),
          state: 'unconfigured',
          plan: null,
          last_run: null,
          last_archive: null,
        }),
      ),
    );
    render(<BackupScheduleStatus />);
    check();
    expect(await screen.findByText('尚未配置', { exact: true })).toBeVisible();
    expect(screen.getByText(/使用本机备份CLI配置与安装/)).toBeVisible();
    expect(screen.queryByText('下次计划')).not.toBeInTheDocument();
    expect(screen.getAllByRole('button')).toHaveLength(1);
  });
  it('keeps an interrupted attempt unconfirmed with no fabricated ending or live-process claim', async () => {
    const value = backupScheduleFixture();
    Object.assign(value.last_run!, {
      status: 'unconfirmed',
      finished_at: null,
      backup_id: null,
      reason_code: 'SCHEDULE_OUTCOME_UNCONFIRMED',
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backupScheduleResponse(value)));
    render(<BackupScheduleStatus />);
    check();
    expect(await screen.findByText('本次结果未确认', { exact: true })).toBeVisible();
    expect(screen.getByText('结束回执未确认；开始于', { exact: false })).toBeVisible();
    expect(screen.queryByText('处理中（任务报告）')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('查看计划与归档依据'));
    expect(screen.getByText('结束回执未确认', { exact: true })).toBeVisible();
  });
  it.each([
    'SCHEDULE_UNAVAILABLE',
    'SCHEDULE_INVALID',
    'SCHEDULE_TARGET_CHANGED',
    'SCHEDULE_UNSUPPORTED',
  ] as const)(
    'shows unavailable reason %s without carrying old archive facts',
    async (reason_code) => {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(
          backupScheduleResponse({
            ...backupScheduleFixture(),
            state: 'unavailable',
            reason_code,
            plan: null,
            last_run: null,
            last_archive: null,
          }),
        ),
      );
      render(<BackupScheduleStatus />);
      check();
      expect(await screen.findByText('计划状态不可核对')).toBeVisible();
      expect(screen.queryByText('最近归档记录')).not.toBeInTheDocument();
      fireEvent.click(screen.getByText('查看计划与归档依据'));
      expect(screen.getByText(reason_code, { exact: true })).toBeVisible();
    },
  );
  it('withdraws old facts immediately, suppresses duplicate clicks and keeps a failed recheck unverified', async () => {
    const pending = later();
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(backupScheduleResponse())
      .mockReturnValueOnce(pending.promise);
    vi.stubGlobal('fetch', fetcher);
    render(<BackupScheduleStatus />);
    check();
    await screen.findByText('已取得计划记录', { exact: true });
    check();
    expect(screen.getByRole('status')).toHaveTextContent('正在核对');
    expect(screen.queryByText('最近归档记录')).not.toBeInTheDocument();
    expect(screen.queryByText('查看计划与归档依据')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '核对备份状态' })).toBeDisabled();
    check();
    expect(fetcher).toHaveBeenCalledTimes(2);
    await act(async () => pending.resolve(new Response('PRIVATE', { status: 503 })));
    expect(screen.getByRole('status')).toHaveTextContent('当前状态未确认');
    expect(screen.queryByText(/PRIVATE/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '核对备份状态' })).toBeEnabled();
  });
  it.each(['network', 'invalid', '403', '404'])(
    'clears previous records on %s and allows only an explicit read retry',
    async (failure) => {
      const fetcher = vi.fn().mockResolvedValueOnce(backupScheduleResponse());
      if (failure === 'network') fetcher.mockRejectedValueOnce(new Error('PRIVATE_PATH_PASSWORD'));
      else
        fetcher.mockResolvedValueOnce(
          failure === 'invalid'
            ? backupScheduleResponse({ ...backupScheduleFixture(), path: 'PRIVATE_PATH_PASSWORD' })
            : new Response('PRIVATE', { status: Number(failure) }),
        );
      fetcher.mockResolvedValueOnce(backupScheduleResponse());
      vi.stubGlobal('fetch', fetcher);
      render(<BackupScheduleStatus />);
      check();
      await screen.findByText('已取得计划记录', { exact: true });
      check();
      await screen.findByText('当前状态未确认', { exact: true });
      expect(screen.queryByText('最近归档记录')).not.toBeInTheDocument();
      expect(screen.queryByText(/PRIVATE/)).not.toBeInTheDocument();
      check();
      await screen.findByText('已取得计划记录', { exact: true });
      expect(fetcher).toHaveBeenCalledTimes(3);
      expect(
        fetcher.mock.calls.every(
          ([url, init]) => url === '/api/v1/backup-schedule' && init.method === 'GET',
        ),
      ).toBe(true);
    },
  );
  it('aborts on close, ignores a noncooperative late response and remounts with no cached facts', async () => {
    const pending = later();
    const fetcher = vi
      .fn()
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(backupScheduleResponse());
    vi.stubGlobal('fetch', fetcher);
    const view = render(<BackupScheduleStatus />);
    check();
    const signal = fetcher.mock.calls[0][1].signal as AbortSignal;
    view.unmount();
    expect(signal.aborted).toBe(true);
    render(<BackupScheduleStatus />);
    await act(async () => pending.resolve(backupScheduleResponse()));
    expect(screen.getByRole('status')).toHaveTextContent('尚未核对');
    expect(screen.queryByText('最近归档记录')).not.toBeInTheDocument();
    expect(fetcher).toHaveBeenCalledTimes(1);
    fireEvent.focus(window);
    fireEvent(document, new Event('visibilitychange'));
    expect(fetcher).toHaveBeenCalledTimes(1);
    check();
    await screen.findByText('已取得计划记录', { exact: true });
  });
});
