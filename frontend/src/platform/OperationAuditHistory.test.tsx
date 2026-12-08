import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { OperationAuditHistory } from './OperationAuditHistory';
import {
  operationAuditCrypto,
  operationPage,
  operationPageRecords,
  operationRecord,
  operationResponse,
  pendingOperationResponse,
  sealOperationRecord,
} from './operation-audit.test-support';

beforeEach(() => vi.stubGlobal('crypto', operationAuditCrypto));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
const readFirst = () => screen.findByText('已读取 20 条，尚有更早记录');
const more = () => screen.getByRole('button', { name: '再读取 20 条操作' });
const reread = () => screen.getByRole('button', { name: '重新读取操作记录' });

describe('explicit private same-page operation history', () => {
  it('makes no read before explicit opening, then reads first20 once without polling or writes', async () => {
    const fetcher = vi.fn().mockResolvedValue(operationResponse());
    vi.stubGlobal('fetch', fetcher);
    const view = render(<OperationAuditHistory explicitOpen={false} />);
    expect(fetcher).not.toHaveBeenCalled();
    expect(screen.queryByRole('region', { name: '操作记录' })).not.toBeInTheDocument();
    view.rerender(<OperationAuditHistory explicitOpen />);
    await readFirst();
    expect(screen.getByText(/首阶段仅覆盖策略和模拟账户命令/)).toBeVisible();
    const row = screen.getAllByRole('listitem')[0];
    expect(within(row).getByText('保存策略草稿', { exact: true })).toBeVisible();
    expect(within(row).getAllByText(operationPage().items[0].object.id)[0]).toBeVisible();
    expect(within(row).getByText('已认证单用户 · HTTP 请求')).toBeVisible();
    fireEvent.click(within(row).getByText('查看前后版本与来源'));
    expect(within(row).getByText('未记录可核对的前版本；不推断为零')).toBeVisible();
    expect(within(row).getByText('草稿修订 3')).toBeVisible();
    expect(within(row).getByText(operationPage().items[0].source_ref)).toBeVisible();
    fireEvent(window, new Event('focus'));
    fireEvent(document, new Event('visibilitychange'));
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher.mock.calls[0][1].method).toBe('GET');
    expect(fetcher.mock.calls[0][0]).toContain('scope=real&kind=all&limit=20');
  });
  it('keeps publish/copy source versions distinct and labels validation as saved rather than passed', async () => {
    const records = [
      operationRecord(1000, 'real', 'strategy.publish'),
      operationRecord(997, 'real', 'strategy.copy'),
      operationRecord(994, 'real', 'strategy.validate'),
    ];
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(operationResponse(operationPageRecords(records))),
    );
    render(<OperationAuditHistory explicitOpen />);
    await screen.findByText('已读取 3 条，已到本次筛选结果起点');
    const rows = screen.getAllByRole('listitem');
    for (const row of rows) fireEvent.click(within(row).getByText('查看前后版本与来源'));
    expect(within(rows[0]).getByText('草稿修订 7')).toBeVisible();
    expect(within(rows[0]).getByText('发布版本 3')).toBeVisible();
    expect(within(rows[1]).getByText('发布版本 7')).toBeVisible();
    expect(within(rows[1]).getByText('草稿修订 1')).toBeVisible();
    expect(within(rows[2]).getByText('命令记录已保存，不表示校验通过')).toBeVisible();
    expect(within(rows[2]).getByText('原校验结果已保存；通过与否需另读原结果')).toBeVisible();
  });
  it('describes program/unauthenticated actors and benchmark revisions without exposing hidden source keys', async () => {
    const benchmark = operationRecord(1000, 'fixture', 'account.open');
    benchmark.actor = { kind: 'local_program', channel: 'local_program' };
    benchmark.object.kind = 'benchmark';
    benchmark.after_version.kind = 'benchmark_revision';
    const anonymous = operationRecord(997, 'fixture', 'strategy.create');
    anonymous.actor = { kind: 'unauthenticated_request', channel: 'http' };
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          operationResponse(
            operationPageRecords([sealOperationRecord(benchmark), sealOperationRecord(anonymous)]),
          ),
        ),
    );
    render(<OperationAuditHistory explicitOpen initialScope="fixture" />);
    await screen.findByText('已读取 2 条，已到本次筛选结果起点');
    expect(screen.getByText('本机程序 · 程序调用')).toBeVisible();
    expect(screen.getByText('未认证请求 · HTTP 请求')).toBeVisible();
    expect(screen.getByText(/此处使用配对策略账户标识/)).toBeVisible();
    const row = screen.getAllByRole('listitem')[0];
    fireEvent.click(within(row).getByText('查看前后版本与来源'));
    expect(within(row).getByText('基准修订 0')).toBeVisible();
    expect(
      screen.queryByText(/idempotency_key|Cookie|password|原始请求正文/),
    ).not.toBeInTheDocument();
  });
  it('appends20+2 and retains the same focused control through pending, completion and repeat clicks', async () => {
    const pending = pendingOperationResponse();
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(operationResponse())
      .mockReturnValueOnce(pending.promise);
    vi.stubGlobal('fetch', fetcher);
    render(<OperationAuditHistory explicitOpen />);
    await readFirst();
    const button = more();
    button.focus();
    fireEvent.click(button);
    expect(screen.getByRole('button', { name: '正在读取更早操作…' })).toBe(button);
    expect(button).toHaveFocus();
    await act(async () => pending.resolve(operationResponse(operationPage(22, 20))));
    await screen.findByText('已读取 22 条，已到本次筛选结果起点');
    expect(screen.getAllByRole('listitem')).toHaveLength(22);
    expect(screen.getByRole('button', { name: '已读完本批操作记录' })).toBe(button);
    expect(button).toHaveFocus();
    expect(button).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(button);
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(fetcher.mock.calls[1][0]).toContain('cursor=closed_cursor_real_all_20');
  });
  it('keeps dated old records unconfirmed after append503 and explicitly retries the original cursor', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(operationResponse())
      .mockResolvedValueOnce(new Response('PRIVATE_ORIGINAL_KEY', { status: 503 }))
      .mockResolvedValueOnce(operationResponse(operationPage(22, 20)));
    vi.stubGlobal('fetch', fetcher);
    render(<OperationAuditHistory explicitOpen />);
    await readFirst();
    const button = more();
    button.focus();
    fireEvent.click(button);
    await screen.findByText('本次读取未获确认；下方仅保留此前已读的有日期快照。');
    expect(screen.getAllByRole('listitem')).toHaveLength(20);
    for (const time of screen.getAllByText(operationPage().snapshot_at)) expect(time).toBeVisible();
    expect(screen.getByRole('alert')).not.toHaveTextContent('PRIVATE_ORIGINAL_KEY');
    expect(screen.getByRole('button', { name: '重试读取更早操作' })).toBe(button);
    fireEvent.click(button);
    await screen.findByText('已读取 22 条，已到本次筛选结果起点');
    expect(button).toHaveFocus();
    expect(fetcher.mock.calls[2][0]).toBe(fetcher.mock.calls[1][0]);
  });
  it('retains an old dated prefix on reread503, then replaces it only after a fresh successful first page', async () => {
    const pending = pendingOperationResponse();
    const oldRecords = [...operationPage().items, ...operationPage(22, 20).items];
    const fresh = operationPageRecords([
      operationRecord(1003, 'real', 'account.state'),
      ...oldRecords,
    ]);
    fresh.snapshot_at = fresh.checked_at = '2026-10-27T02:01:00.123456+00:00';
    fresh.expires_at = '2026-10-27T02:16:00.123456+00:00';
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(operationResponse())
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(operationResponse(fresh));
    vi.stubGlobal('fetch', fetcher);
    render(<OperationAuditHistory explicitOpen />);
    await readFirst();
    fireEvent.click(reread());
    expect(screen.getAllByRole('listitem')).toHaveLength(20);
    expect(screen.getByText(/正在重新核对；下方是此前已读/)).toBeVisible();
    await act(async () => pending.resolve(new Response('PRIVATE', { status: 503 })));
    await screen.findByText('本次读取未获确认；下方仅保留此前已读的有日期快照。');
    expect(screen.getAllByRole('listitem')).toHaveLength(20);
    fireEvent.click(reread());
    await screen.findByText('登记账户运行状态', { exact: true });
    expect(screen.getAllByRole('listitem')).toHaveLength(20);
    expect(screen.queryByText(/本次读取未获确认；/)).not.toBeInTheDocument();
    expect(fetcher.mock.calls[1][0]).toBe(fetcher.mock.calls[2][0]);
    expect(fetcher.mock.calls[2][0]).not.toContain('cursor=');
  });
  it.each([403, 404, 409, 'bad-dto'] as const)(
    'withdraws every old page after append%s and never resurrects it on subsequent503',
    async (failure) => {
      const fetcher = vi
        .fn()
        .mockResolvedValueOnce(operationResponse())
        .mockResolvedValueOnce(
          typeof failure === 'number'
            ? new Response('PRIVATE', { status: failure })
            : operationResponse({ secret: 'PRIVATE' }),
        )
        .mockResolvedValueOnce(new Response('PRIVATE', { status: 503 }));
      vi.stubGlobal('fetch', fetcher);
      render(<OperationAuditHistory explicitOpen />);
      await readFirst();
      const button = more();
      button.focus();
      fireEvent.click(button);
      await screen.findByRole('alert');
      expect(screen.queryAllByRole('listitem')).toHaveLength(0);
      expect(screen.queryByText('本次读取依据')).not.toBeInTheDocument();
      expect(document.querySelector('[data-operation-audit-append]')).toBeNull();
      expect(reread()).toHaveFocus();
      fireEvent.click(reread());
      await screen.findByRole('alert');
      expect(screen.queryAllByRole('listitem')).toHaveLength(0);
      expect(screen.queryByText('PRIVATE')).not.toBeInTheDocument();
    },
  );
  it('changes scope/kind with a new first page, cancels only the old reader, and rejects its late completion', async () => {
    const pending = pendingOperationResponse();
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(operationResponse())
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(operationResponse(operationPage(0, 0, 'fixture')))
      .mockResolvedValueOnce(operationResponse(operationPage(22, 0, 'fixture', 'account')));
    vi.stubGlobal('fetch', fetcher);
    render(<OperationAuditHistory explicitOpen />);
    await readFirst();
    fireEvent.click(more());
    const oldSignal = fetcher.mock.calls[1][1].signal as AbortSignal;
    fireEvent.change(screen.getByLabelText('记录范围'), { target: { value: 'fixture' } });
    await screen.findByText(/本次快照在所选范围与对象筛选下没有记录/);
    expect(oldSignal.aborted).toBe(true);
    await act(async () => pending.resolve(operationResponse(operationPage(22, 20))));
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
    fireEvent.change(screen.getByLabelText('操作对象'), { target: { value: 'account' } });
    await screen.findByText('已读取 11 条，已到本次筛选结果起点');
    expect(screen.getAllByRole('listitem')).toHaveLength(11);
    expect(fetcher.mock.calls[2][0]).toBe(
      '/api/v1/system/operation-audit?scope=fixture&kind=all&limit=20',
    );
    expect(fetcher.mock.calls[3][0]).toBe(
      '/api/v1/system/operation-audit?scope=fixture&kind=account&limit=20',
    );
  });
  it('closing one observer cancels only its own pending read and remount never reuses its old pages', async () => {
    const first = pendingOperationResponse(),
      second = pendingOperationResponse();
    const fetcher = vi
      .fn()
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)
      .mockResolvedValueOnce(operationResponse(operationPage(0)));
    vi.stubGlobal('fetch', fetcher);
    const a = render(<OperationAuditHistory explicitOpen />);
    const b = render(<OperationAuditHistory explicitOpen initialScope="fixture" />);
    const firstSignal = fetcher.mock.calls[0][1].signal as AbortSignal,
      secondSignal = fetcher.mock.calls[1][1].signal as AbortSignal;
    a.rerender(<OperationAuditHistory explicitOpen={false} />);
    expect(firstSignal.aborted).toBe(true);
    expect(secondSignal.aborted).toBe(false);
    await act(async () => {
      first.resolve(operationResponse());
      second.resolve(operationResponse(operationPage(0, 0, 'fixture')));
    });
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
    b.unmount();
    a.rerender(<OperationAuditHistory explicitOpen />);
    await screen.findByText(/本次快照在所选范围与对象筛选下没有记录/);
    expect(fetcher.mock.calls[2][0]).not.toContain('cursor');
  });
  it('keeps the original monotonic expiry across append and only reads a new head on explicit intent', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(0);
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(operationResponse())
      .mockResolvedValueOnce(operationResponse(operationPage(22, 20)))
      .mockResolvedValueOnce(operationResponse(operationPage(0)));
    vi.stubGlobal('fetch', fetcher);
    render(<OperationAuditHistory explicitOpen />);
    await readFirst();
    clock.mockReturnValue(100000);
    fireEvent.click(more());
    await screen.findByText('已读取 22 条，已到本次筛选结果起点');
    clock.mockReturnValue(900001);
    fireEvent(window, new Event('pageshow'));
    expect(screen.getByRole('alert')).toHaveTextContent('本次读取已过期');
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
    expect(fetcher).toHaveBeenCalledTimes(2);
    fireEvent.click(reread());
    await screen.findByText(/本次快照在所选范围与对象筛选下没有记录/);
    expect(fetcher).toHaveBeenCalledTimes(3);
  });
  it('does not send an append after expiry even before an expiry event is delivered', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(0);
    const fetcher = vi.fn().mockResolvedValueOnce(operationResponse());
    vi.stubGlobal('fetch', fetcher);
    render(<OperationAuditHistory explicitOpen />);
    await readFirst();
    clock.mockReturnValue(900001);
    fireEvent.click(more());
    expect(screen.getByRole('alert')).toHaveTextContent('本次读取已过期');
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it('expires the retained old prefix without aborting a separately requested new first-page read', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(0),
      pending = pendingOperationResponse();
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(operationResponse())
      .mockReturnValueOnce(pending.promise);
    vi.stubGlobal('fetch', fetcher);
    render(<OperationAuditHistory explicitOpen />);
    await readFirst();
    clock.mockReturnValue(890000);
    fireEvent.click(reread());
    const signal = fetcher.mock.calls[1][1].signal as AbortSignal;
    clock.mockReturnValue(900001);
    fireEvent(document, new Event('visibilitychange'));
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
    expect(signal.aborted).toBe(false);
    await act(async () => pending.resolve(operationResponse(operationPage(0))));
    await screen.findByText(/本次快照在所选范围与对象筛选下没有记录/);
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it.each([503, 'network', 'bad-dto'] as const)(
    'never calls first-read%s an empty audit or exposes private diagnostics',
    async (failure) => {
      const fetcher = vi.fn();
      if (failure === 'network') fetcher.mockRejectedValue(new Error('PRIVATE_PASSWORD'));
      else
        fetcher.mockResolvedValue(
          failure === 503
            ? new Response('PRIVATE_PASSWORD', { status: 503 })
            : operationResponse({ private: 'PRIVATE_PASSWORD' }),
        );
      vi.stubGlobal('fetch', fetcher);
      render(<OperationAuditHistory explicitOpen />);
      const notice = await screen.findByRole('alert');
      expect(notice).not.toHaveTextContent('PRIVATE_PASSWORD');
      expect(screen.queryByText(/没有记录；/)).not.toBeInTheDocument();
      expect(screen.queryAllByRole('listitem')).toHaveLength(0);
      expect(fetcher).toHaveBeenCalledTimes(1);
    },
  );
});
