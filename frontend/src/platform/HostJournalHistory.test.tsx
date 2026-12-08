import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { HostJournalHistory } from './HostJournalHistory';
import { configureApiAccess } from './api-fetch';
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
const loaded = () => screen.findByText('已核验本机目录内 22 条记录，展示最近 20 条。');
const refresh = () => screen.getByRole('button', { name: '重新读取本机记录' });
describe('explicit independent bounded host history', () => {
  it('shows v2 monitor configuration in the existing details without the relay URL', async () => {
    const row = hostRecord(1, 'config.observed_effective');
    const prior = row.finished!.details;
    if (prior?.kind !== 'configuration_effective') throw new Error('fixture');
    const summary = {
      ...prior.summary,
      intraday_monitor_enabled: true,
      intraday_source_fingerprint: 'e'.repeat(64),
    };
    row.finished!.details = { kind: 'configuration_effective_v2', summary };
    row.finished!.after_version!.sha256 = hostHash(summary);
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(hostResponse(hostPage(1, [sealHostRecord(row)]))),
    );
    render(<HostJournalHistory explicitOpen />);
    await screen.findByText('已核验本机目录内 1 条记录，展示最近 1 条。');
    fireEvent.click(screen.getByText('查看观察依据与结果'));
    expect(screen.getByText('盘中监控开关')).toBeVisible();
    expect(screen.getByText('盘中来源配置摘要')).toBeVisible();
    expect(screen.getByText('e'.repeat(64))).toBeVisible();
    expect(screen.queryByText(/http:\/\/127\.0\.0\.1/)).toBeNull();
  });
  it.each([false, true])(
    'shows prepare input research_only=%s without claiming a started Worker',
    async (researchOnly) => {
      const row = hostRecord(1, 'worker.control.prepare');
      row.finished!.details = { kind: 'worker_control_prepared', research_only: researchOnly };
      const fetcher = vi.fn().mockResolvedValue(hostResponse(hostPage(1, [sealHostRecord(row)])));
      vi.stubGlobal('fetch', fetcher);
      render(<HostJournalHistory explicitOpen />);
      expect(await screen.findByText('Worker 控制票据已准备 · 完成登记原件已核验')).toBeVisible();
      fireEvent.click(screen.getByText('查看观察依据与结果'));
      expect(
        screen.getByText(`原准备模式：${researchOnly ? '研究模式' : '完整队列模式'}。`),
      ).toBeVisible();
      expect(screen.getByText(/此操作未启动 Worker，也不证明 Worker 正在运行/)).toBeVisible();
      expect(screen.getByText(/读取 ready 不登记操作记录/)).toBeVisible();
      expect(screen.queryByText('服务端已准备导出正文')).toBeNull();
      expect(screen.queryByRole('button', { name: /启动|停止|重试|登记/ })).toBeNull();
      fireEvent(window, new Event('focus'));
      fireEvent(document, new Event('visibilitychange'));
      expect(fetcher).toHaveBeenCalledOnce();
    },
  );
  it('keeps repeated stop observations on one launch separate from a new STOP or stop clock', async () => {
    const rows = [hostRecord(2, 'worker.control.stop'), hostRecord(1, 'worker.control.stop')];
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(hostResponse(hostPage(2, rows))));
    render(<HostJournalHistory explicitOpen />);
    await screen.findByText('已核验本机目录内 2 条记录，展示最近 2 条。');
    const records = screen.getAllByRole('article');
    expect(records).toHaveLength(2);
    for (const record of records) {
      expect(within(record).getByText('原停止完成结果已核验 · 完成登记原件已核验')).toBeVisible();
      fireEvent.click(within(record).getByText('查看观察依据与结果'));
      expect(within(record).getByText(/不是本次对控制目录原件的重新核验/)).toBeVisible();
      expect(within(record).getByText(/重复 stop 可能只复核既有完成结果/)).toBeVisible();
      expect(within(record).getByText(/不是原 Worker 停止时间/)).toBeVisible();
      for (const label of ['原 Worker 退出码', '原 launcher 退出码']) {
        expect(
          within(within(record).getByText(label).closest('div')!).getByText('0'),
        ).toBeVisible();
      }
      expect(
        within(record).queryByText(/原停止时间|launch_sha256|result_sha256|控制目录路径/),
      ).toBeNull();
    }
    expect(screen.queryByRole('button', { name: /启动|停止|取消任务/ })).toBeNull();
    expect(fetch).toHaveBeenCalledOnce();
  });
  it.each(['worker.control.prepare', 'worker.control.stop'] as const)(
    'does not turn unknown %s into a confirmed control result',
    async (action) => {
      const unknown = hostRecord(1, action),
        pending = hostRecord(2, action, true);
      Object.assign(unknown.finished!, {
        outcome: 'unconfirmed',
        reason: 'SOURCE_OUTCOME_UNCONFIRMED',
        object: null,
        details: null,
        after_version: null,
        source_refs: [],
      });
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(hostResponse(hostPage(2, [pending, sealHostRecord(unknown)]))),
      );
      render(<HostJournalHistory explicitOpen />);
      expect(await screen.findByText(/仅观察到开始登记，业务结果尚未确认/)).toBeVisible();
      expect(screen.getByText('业务结果尚未确认 · 完成登记原件已核验')).toBeVisible();
      for (const summary of screen.getAllByText('查看观察依据与结果')) fireEvent.click(summary);
      expect(screen.queryByText('原 Worker 退出码')).toBeNull();
      expect(screen.queryByText(/原准备模式：/)).toBeNull();
      expect(fetch).toHaveBeenCalledOnce();
    },
  );
  it('withdraws prior Worker facts on a private field and never renders the field', async () => {
    const row = hostRecord(1, 'worker.control.stop'),
      bad = structuredClone(row);
    Reflect.set(bad.finished!.details!, 'control_directory', 'PRIVATE_CONTROL_PATH');
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(hostResponse(hostPage(1, [row])))
        .mockResolvedValueOnce(hostResponse(hostPage(1, [sealHostRecord(bad)]))),
    );
    render(<HostJournalHistory explicitOpen />);
    await screen.findByText('原停止完成结果已核验 · 完成登记原件已核验');
    fireEvent.click(refresh());
    expect(await screen.findByRole('alert')).toHaveTextContent('已清除先前内容');
    expect(screen.queryAllByRole('article')).toHaveLength(0);
    expect(screen.queryByText(/PRIVATE_CONTROL_PATH/)).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(2);
  });
  it('shows private candidate purpose and four original clocks without calling verification final completion', async () => {
    const row = hostRecord(1, 'review_candidate.write');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(hostResponse(hostPage(1, [row]))));
    render(<HostJournalHistory explicitOpen />);
    expect(await screen.findByText('写入私有工程候选文件')).toBeVisible();
    expect(
      screen.getByText('私有工程候选文件已写入（仍未批准） · 完成登记原件已核验'),
    ).toBeVisible();
    fireEvent.click(screen.getByText('查看观察依据与结果'));
    expect(screen.getByText(/本资料包未批准金融用途/)).toBeVisible();
    expect(screen.getByText(/也未授予业务衍生导出权限/)).toBeVisible();
    expect(screen.getByText(/不是 HTTP 下载、浏览器收取或文件保存回报/)).toBeVisible();
    const d = row.finished!.details;
    if (d?.kind !== 'review_candidate_written') throw new Error('fixture');
    for (const [label, value] of [
      ['原读取开始时间', d.read_started_at],
      ['原读取结束时间', d.read_completed_at],
      ['原文件写入开始时间', d.write_started_at],
      ['原文件检查采样时间', d.files_verified_at],
    ]) {
      const field = screen.getByText(label).closest('div')!;
      expect(within(field).getByText(value)).toBeVisible();
      expect(field.querySelector('time')).toHaveAttribute('datetime', value);
    }
    expect(screen.getByText(/在写入收据之前采样，不是三文件最终重开完成时间/)).toBeVisible();
    const files = screen.getByText('查看三个文件的长度与摘要').closest('details')!;
    expect(files.open).toBe(false);
    fireEvent.click(within(files).getByText('查看三个文件的长度与摘要'));
    for (const [key, label] of [
      ['candidate', '候选正文'],
      ['review', '复核摘要'],
      ['receipt', '操作收据'],
    ] as const) {
      const field = within(files).getByText(label).closest('div')!;
      expect(field).toHaveTextContent(`${d.files[key].bytes} 字节`);
      expect(within(field).getByText(d.files[key].sha256)).toBeVisible();
    }
    expect(
      screen.getByText(/不在页面展示私有路径、读取 token、数据库身份或候选正文/),
    ).toBeVisible();
    expect(screen.queryByRole('button', { name: /下载|导出/ })).toBeNull();
    fireEvent(window, new Event('focus'));
    fireEvent(document, new Event('visibilitychange'));
    expect(fetch).toHaveBeenCalledOnce();
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });
  it.each([false, true])(
    'keeps private candidate unknown distinct from generated files (started-only=%s)',
    async (pending) => {
      let row = hostRecord(1, 'review_candidate.write', pending);
      if (!pending) {
        Object.assign(row.finished!, {
          outcome: 'unconfirmed',
          reason: 'SOURCE_OUTCOME_UNCONFIRMED',
          object: null,
          after_version: null,
          details: null,
          source_refs: [],
        });
        row = sealHostRecord(row);
      }
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(hostResponse(hostPage(1, [row]))));
      render(<HostJournalHistory explicitOpen />);
      await screen.findByText('写入私有工程候选文件');
      expect(
        screen.getByText(
          pending ? /仅观察到开始登记，业务结果尚未确认/ : '业务结果尚未确认 · 完成登记原件已核验',
        ),
      ).toBeVisible();
      fireEvent.click(screen.getByText('查看观察依据与结果'));
      expect(screen.queryByText('查看三个文件的长度与摘要')).toBeNull();
      expect(screen.queryByText(/候选文件已写入/)).toBeNull();
      expect(screen.queryByRole('button', { name: /下载|重写|补登记/ })).toBeNull();
      expect(fetch).toHaveBeenCalledOnce();
    },
  );
  it('withdraws malformed candidate metadata without exposing its private field', async () => {
    const row = hostRecord(1, 'review_candidate.write');
    Object.assign(row.finished!.details!, { output: 'PRIVATE_PATH_SHOULD_NOT_RENDER' });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(hostResponse(hostPage(1, [sealHostRecord(row)]))),
    );
    render(<HostJournalHistory explicitOpen />);
    expect(await screen.findByRole('alert')).toHaveTextContent('已清除先前内容');
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
    expect(screen.queryByText(/PRIVATE_PATH/)).toBeNull();
    expect(fetch).toHaveBeenCalledOnce();
  });
  it.each([
    ['created', '原运行回执：已生成归档'],
    ['not_due', '原运行回执：本周期无需新增归档'],
    ['rejected', '原运行回执：本次处理被拒绝'],
    ['unconfirmed', '原运行回执：本次结果未确认'],
  ] as const)(
    'keeps original run %s and its source facts separate from journal admission',
    async (status, label) => {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(hostResponse(hostPage(1, [hostScheduleRunRecord(status)]))),
      );
      render(<HostJournalHistory explicitOpen />);
      expect(await screen.findByText('备份计划运行')).toBeVisible();
      expect(screen.getByText(`${label} · 完成登记原件已核验`)).toBeVisible();
      fireEvent.click(screen.getByText('查看观察依据与结果'));
      expect(screen.getByText('原运行开始时间')).toBeVisible();
      expect(screen.getByText('原运行结束时间')).toBeVisible();
      expect(screen.getByText('3'.repeat(32))).toBeVisible();
      expect(screen.getByText(/原运行开始回执 · 100 字节/)).toBeVisible();
      expect(screen.getByText(/原运行结果回执 · 200 字节/)).toBeVisible();
      expect(screen.getByText(/未记录保留策略结果或移除数量/)).toBeVisible();
      if (status === 'created') {
        expect(screen.getByText('4'.repeat(32))).toBeVisible();
        expect(screen.getByText(/本次读取未重新核验归档或执行恢复/)).toBeVisible();
      } else {
        expect(screen.getByText(/原运行回执未确认归档；不表示磁盘上没有归档/)).toBeVisible();
      }
      if (status === 'not_due')
        expect(screen.getByText(/不表示本次创建了备份或完成了采集/)).toBeVisible();
      fireEvent(window, new Event('focus'));
      fireEvent(document, new Event('visibilitychange'));
      expect(fetch).toHaveBeenCalledOnce();
    },
  );
  it('retains a known archive without turning an unconfirmed run into success', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(hostResponse(hostPage(1, [hostScheduleRunRecord('unconfirmed', true)]))),
    );
    render(<HostJournalHistory explicitOpen />);
    await screen.findByText('原运行回执：本次结果未确认 · 完成登记原件已核验');
    fireEvent.click(screen.getByText('查看观察依据与结果'));
    expect(screen.getByText('4'.repeat(32))).toBeVisible();
    expect(screen.getByText(/归档存在不代表运行结果已确认/)).toBeVisible();
    expect(screen.queryByText(/原运行回执：已生成归档/)).toBeNull();
    expect(fetch).toHaveBeenCalledOnce();
  });
  it('does not call a started-only run active or invent a result receipt', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(hostResponse(hostPage(1, [hostRecord(1, 'backup.schedule.run', true)]))),
    );
    render(<HostJournalHistory explicitOpen />);
    await screen.findByText(/仅观察到开始登记，业务结果尚未确认/);
    fireEvent.click(screen.getByText('查看观察依据与结果'));
    expect(screen.queryByText('原运行结束时间')).toBeNull();
    expect(screen.getByText(/不代表操作仍在运行/)).toBeVisible();
    expect(screen.getAllByText('未记录')).toHaveLength(2);
  });
  it.each([
    ['prediction.prepare_export', '准备预测导出', '读取上下文摘要'],
    ['account.prepare_export', '准备账户账本导出', '账本版本'],
    ['comparison.prepare_export', '准备账户比较导出', '原结果已知时间'],
  ] as const)(
    'shows %s original object references without treating preparation as saving',
    async (action, label, field) => {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(hostResponse(hostPage(1, [hostRecord(1, action)]))),
      );
      render(<HostJournalHistory explicitOpen />);
      expect(await screen.findByText(label)).toBeVisible();
      fireEvent.click(screen.getByText('查看观察依据与结果'));
      expect(screen.getByText(field)).toBeVisible();
      expect(screen.getByText(/仅证明服务端准备了这些正文/)).toBeVisible();
      expect(screen.getByText(/所列时间是记录器采样/)).toBeVisible();
      expect(screen.getByText('原版本引用').nextElementSibling).toHaveTextContent('未记录');
      expect(screen.getByText('结果版本引用').nextElementSibling).toHaveTextContent('未记录');
      expect(fetch).toHaveBeenCalledOnce();
    },
  );
  it('does not read without explicit open; summarizes action/object/actor/time and expands original references on page', async () => {
    const fetcher = vi.fn().mockResolvedValue(hostResponse());
    vi.stubGlobal('fetch', fetcher);
    const view = render(<HostJournalHistory explicitOpen={false} />);
    expect(fetcher).not.toHaveBeenCalled();
    view.rerender(<HostJournalHistory explicitOpen />);
    await loaded();
    expect(screen.getByRole('region', { name: '本机敏感操作记录' })).toHaveClass('host-journal');
    expect(screen.getAllByRole('listitem')).toHaveLength(20);
    const row = screen.getAllByRole('listitem')[0];
    expect(within(row).getByText('准备回测报告导出')).toBeVisible();
    expect(within(row).getByText('已认证单用户请求 · HTTP')).toBeVisible();
    expect(within(row).getByText(/回测报告 ·/)).toBeVisible();
    expect(within(row).getByText(hostRecord().started.occurred_at)).toBeVisible();
    fireEvent.click(within(row).getByText('查看观察依据与结果'));
    expect(within(row).getByText(hostRecord().id)).toBeVisible();
    expect(within(row).getByText(/不证明浏览器收取或文件已保存到磁盘/)).toBeVisible();
    expect(within(row).getByText(/所列时间是记录器采样，不是事务提交或下载完成时间/)).toBeVisible();
    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.queryByRole('button', { name: /更早|再读取/ })).toBeNull();
    fireEvent(window, new Event('focus'));
    fireEvent(document, new Event('visibilitychange'));
    expect(fetcher).toHaveBeenCalledOnce();
    expect(fetcher.mock.calls[0][0]).toBe('/api/v1/system/host-journal');
  });
  it('explains a disabled root without fabricating an empty checked history', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(hostResponse(disabledHostPage())));
    render(<HostJournalHistory explicitOpen />);
    expect(await screen.findByText('本机操作登记未启用，未读取本机记录目录。')).toBeVisible();
    expect(screen.queryByText(/目录暂无记录|目录内 0 条/)).toBeNull();
  });
  it('distinguishes an available empty root from disabled/unavailable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(hostResponse(hostPage(0))));
    render(<HostJournalHistory explicitOpen />);
    expect(await screen.findByText('本次核验的目录暂无记录。')).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
  });
  it('clears old facts for closed capacity503 and requests an explicit new-directory configuration without automatic action', async () => {
    const capacity = {
      detail: {
        code: 'HOST_JOURNAL_CAPACITY',
        message:
          '本机目录超过1000次操作的完整读取上限，当前列表未确认；请保留原件并使用新的记录目录。',
      },
    };
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(hostResponse())
      .mockResolvedValueOnce(hostResponse(capacity, 503));
    vi.stubGlobal('fetch', fetcher);
    render(<HostJournalHistory explicitOpen />);
    await loaded();
    fireEvent.click(refresh());
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('超过 1000 次操作');
    expect(alert).toHaveTextContent('请保留原件');
    expect(alert).toHaveTextContent('指定新的记录目录');
    expect(alert).toHaveTextContent('不会自动清理或切换目录');
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
    expect(screen.queryByText(/目录暂无记录/)).toBeNull();
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });
  it('never presents a started-only record as running or successful', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(hostResponse(hostPage(1, [hostRecord(1, 'backup.create', true)]))),
    );
    render(<HostJournalHistory explicitOpen />);
    await screen.findByText(/仅观察到开始登记，业务结果尚未确认/);
    expect(screen.queryByText('已创建备份')).toBeNull();
    fireEvent.click(screen.getByText('查看观察依据与结果'));
    expect(screen.getByText(/不代表操作仍在运行/)).toBeVisible();
    expect(screen.getAllByText('未记录')).toHaveLength(2);
  });
  it('keeps created/toc-only/retention unknown separate', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(hostResponse(hostPage(1, [hostRecord(1, 'backup.create')]))),
    );
    render(<HostJournalHistory explicitOpen />);
    await screen.findByText(/已创建备份/);
    fireEvent.click(screen.getByText('查看观察依据与结果'));
    expect(screen.getByText(/不能认定旧备份已移除/)).toBeVisible();
    expect(screen.getByText(/仅目录核验/)).toBeVisible();
  });
  it.each(['503', 'invalid', 'withdrawn', 'unconfirmed'] as const)(
    'clears prior facts for %s and refreshes only after another click',
    async (kind) => {
      const next = pendingHostResponse();
      const fetcher = vi
        .fn()
        .mockResolvedValueOnce(hostResponse())
        .mockReturnValueOnce(next.promise)
        .mockResolvedValueOnce(hostResponse(hostPage(0)));
      vi.stubGlobal('fetch', fetcher);
      render(<HostJournalHistory explicitOpen />);
      await loaded();
      const button = refresh();
      button.focus();
      fireEvent.click(button);
      expect(screen.queryAllByRole('listitem')).toHaveLength(0);
      expect(refresh()).toBe(button);
      expect(button).toHaveFocus();
      let response = hostResponse({}, 503);
      if (kind === 'invalid') response = hostResponse({ ...hostPage(), scope: 'fixture' });
      if (kind === 'withdrawn') response = hostResponse({}, 403);
      if (kind === 'unconfirmed')
        response = hostResponse({
          ...disabledHostPage(),
          state: 'unconfirmed',
          reason_code: 'HOST_JOURNAL_UNCONFIRMED',
        });
      await act(async () => next.resolve(response));
      await screen.findByRole('alert');
      expect(screen.queryAllByRole('listitem')).toHaveLength(0);
      expect(screen.queryByText(/目录暂无记录|目录内 0 条/)).toBeNull();
      expect(fetcher).toHaveBeenCalledTimes(2);
      fireEvent.click(button);
      await screen.findByText('本次核验的目录暂无记录。');
      expect(fetcher).toHaveBeenCalledTimes(3);
    },
  );
  it('aborts only its original reader; a cancelled late503 cannot clear the new mount', async () => {
    const old = pendingHostResponse();
    const fetcher = vi.fn().mockReturnValueOnce(old.promise).mockResolvedValueOnce(hostResponse());
    vi.stubGlobal('fetch', fetcher);
    const view = render(<HostJournalHistory explicitOpen />);
    const oldSignal = fetcher.mock.calls[0][1].signal as AbortSignal;
    view.rerender(<HostJournalHistory explicitOpen={false} />);
    expect(oldSignal.aborted).toBe(true);
    view.rerender(<HostJournalHistory explicitOpen />);
    await loaded();
    await act(async () => old.resolve(hostResponse({}, 503)));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getAllByRole('listitem')).toHaveLength(20);
    expect((fetcher.mock.calls[1][1].signal as AbortSignal).aborted).toBe(false);
  });
  it('reopening obtains a fresh first20 and a new independent controller', async () => {
    const fetcher = vi.fn().mockImplementation(() => Promise.resolve(hostResponse()));
    vi.stubGlobal('fetch', fetcher);
    const view = render(<HostJournalHistory explicitOpen />);
    await loaded();
    view.rerender(<HostJournalHistory explicitOpen={false} />);
    view.rerender(<HostJournalHistory explicitOpen />);
    await loaded();
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(fetcher.mock.calls[0][1].signal).not.toBe(fetcher.mock.calls[1][1].signal);
    expect(sessionStorage.length).toBe(0);
    expect(localStorage.length).toBe(0);
  });
  it('keeps a separate visible observer alive when another journal closes', async () => {
    const first = pendingHostResponse(),
      second = pendingHostResponse();
    const fetcher = vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    vi.stubGlobal('fetch', fetcher);
    const one = render(<HostJournalHistory explicitOpen />),
      two = render(<HostJournalHistory explicitOpen />);
    one.unmount();
    expect(fetcher.mock.calls[0][1].signal.aborted).toBe(true);
    expect(fetcher.mock.calls[1][1].signal.aborted).toBe(false);
    await act(async () => second.resolve(hostResponse(hostPage(0))));
    await screen.findByText('本次核验的目录暂无记录。');
    two.unmount();
  });
  it('shows a recorded business unknown result without converting it to a successful backup', async () => {
    const row = hostRecord(1, 'backup.create');
    Object.assign(row.finished!, {
      object: null,
      after_version: null,
      source_refs: [],
      outcome: 'unconfirmed',
      reason: 'SOURCE_OUTCOME_UNCONFIRMED',
      details: null,
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(hostResponse(hostPage(1, [sealHostRecord(row)]))),
    );
    render(<HostJournalHistory explicitOpen />);
    await waitFor(() =>
      expect(screen.getByText('业务结果尚未确认 · 完成登记原件已核验')).toBeVisible(),
    );
    expect(screen.queryByText('已创建备份')).toBeNull();
  });
});
