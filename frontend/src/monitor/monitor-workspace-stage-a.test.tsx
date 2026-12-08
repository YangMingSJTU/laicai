import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { useState } from 'react';
import { MonitorWorkspace } from './MonitorWorkspace';
import { monitorDemo } from './monitor-demo';
import { sampledMonitorFixture } from './monitor-sampling.test-support';
import { monitorCommands } from './monitor-command';
import type { MonitorDrafts } from './monitor-drafts';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it('keeps independent per-instrument drafts when quick-setting, selecting and closing the editor', async () => {
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  render(<MonitorWorkspace mode="demo" onBrowseMarket={vi.fn()} />);
  await screen.findByText('4.012');
  fireEvent.click(screen.getByRole('button', { name: '设置沪深300ETF · 演示条件' }));
  fireEvent.change(screen.getByLabelText('候选类型'), { target: { value: 'sell' } });
  fireEvent.change(screen.getByLabelText('触发方式'), { target: { value: 'cross_below' } });
  fireEvent.change(screen.getByLabelText('目标价格'), { target: { value: '4.050' } });
  expect(screen.getByLabelText('条件预览')).toHaveTextContent('价格下穿 4.050 时，记录卖出候选');
  expect(screen.getByLabelText('条件预览')).toHaveTextContent('仅说明距离');
  fireEvent.click(screen.getByRole('button', { name: '设置示例股票 · 演示条件' }));
  expect(screen.getByLabelText('目标价格')).toHaveValue('');
  fireEvent.change(screen.getByLabelText('目标价格'), { target: { value: '1400.00' } });
  fireEvent.change(screen.getByLabelText('监控标的'), { target: { value: 'TEST:510300' } });
  expect(screen.getByLabelText('目标价格')).toHaveValue('4.050');
  expect(screen.getByLabelText('候选类型')).toHaveValue('sell');
  expect(screen.getByLabelText('触发方式')).toHaveValue('cross_below');
  fireEvent.click(screen.getByRole('button', { name: '收起设置' }));
  expect(screen.queryByLabelText('目标价格')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '设置示例股票 · 演示条件' }));
  expect(screen.getByLabelText('目标价格')).toHaveValue('1400.00');
  expect(fetcher).not.toHaveBeenCalled();
});

it('preserves only user drafts in a stable owner across real keyed mode unmounts', async () => {
  function Owner() {
    const [mode, setMode] = useState<'real' | 'demo'>('real');
    const [drafts, setDrafts] = useState<MonitorDrafts>({});
    return (
      <>
        <button onClick={() => setMode((value) => (value === 'real' ? 'demo' : 'real'))}>
          切换模式
        </button>
        <MonitorWorkspace
          key={mode}
          mode={mode}
          draftOwner={{ drafts, setDrafts }}
          onBrowseMarket={vi.fn()}
        />
      </>
    );
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(monitorDemo())),
  );
  render(<Owner />);
  await screen.findByText('4.012');
  fireEvent.click(screen.getByRole('button', { name: '设置价格条件' }));
  fireEvent.change(screen.getByLabelText('目标价格'), { target: { value: '4.234' } });
  fireEvent.click(screen.getByRole('button', { name: '切换模式' }));
  await screen.findByText(/报价、标的与提醒均为合成数据/);
  fireEvent.click(screen.getByRole('button', { name: '设置价格条件' }));
  expect(screen.getByLabelText('目标价格')).toHaveValue('');
  fireEvent.change(screen.getByLabelText('目标价格'), { target: { value: '4.567' } });
  fireEvent.click(screen.getByRole('button', { name: '切换模式' }));
  await screen.findByText('4.012');
  fireEvent.click(screen.getByRole('button', { name: '设置价格条件' }));
  expect(screen.getByLabelText('目标价格')).toHaveValue('4.234');
});

it('keeps saved rules outside the current quote batch visible and separates disabled conditions', async () => {
  const value = monitorDemo();
  value.rules[0].enabled = false;
  value.rules.push({
    ...value.rules[0],
    id: crypto.randomUUID(),
    instrument_id: 'TEST:OTHER',
    threshold: '9.99',
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(value)),
  );
  render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('4.012');
  expect(screen.getByText('已保存条件均已停用')).toBeInTheDocument();
  expect(screen.getByRole('region', { name: '其他已保存条件' })).toHaveTextContent('TEST:OTHER');
  expect(
    within(screen.getByRole('region', { name: '其他已保存条件' })).getByRole('button', {
      name: '启用TEST:OTHER上穿9.99',
    }),
  ).toBeEnabled();
  expect(screen.queryByText(/基线已就绪/)).not.toBeInTheDocument();
});

it('does not turn a failed read into zero instruments, rules or records', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new TypeError('TEST transport failure');
    }),
  );
  render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('监控读取未完成');
  expect(screen.getByText('标的与条件待核对')).toBeInTheDocument();
  expect(screen.getByText('记录读取待核对')).toBeInTheDocument();
  expect(screen.getByText('等待服务确认，不作为零条')).toBeInTheDocument();
  expect(document.querySelectorAll('.monitor-count')).toHaveLength(0);
  expect(screen.queryByText('尚未设置关注条件')).not.toBeInTheDocument();
});

it('retains every saved condition when the admitted batch has no instruments', async () => {
  const value = monitorDemo();
  value.quote_status = 'unavailable';
  value.fresh_until = null;
  value.instruments = [];
  value.alerts = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(value)),
  );
  render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  const rules = await screen.findByRole('region', { name: '其他已保存条件' });
  expect(rules).toHaveTextContent('TEST:510300');
  expect(rules).toHaveTextContent('上穿 4.000');
  expect(
    within(rules).getByRole('button', { name: '停用TEST:510300上穿4.000' }),
  ).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '添加价格条件' })).toBeDisabled();
});

it('keeps the selected draft but withdraws read facts when a later request fails', async () => {
  const value = sampledMonitorFixture();
  const fetcher = vi.fn(async () => json(value));
  vi.stubGlobal('fetch', fetcher);
  const view = render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('4.012');
  fireEvent.click(screen.getByRole('button', { name: '设置价格条件' }));
  fireEvent.change(screen.getByLabelText('目标价格'), { target: { value: '4.123' } });
  fireEvent.click(screen.getByRole('button', { name: '查看依据' }));
  fetcher.mockRejectedValueOnce(new TypeError('TEST lost read'));
  fireEvent.click(screen.getByRole('button', { name: '刷新监控' }));
  await screen.findByText('监控读取未完成');
  expect(screen.getByLabelText('目标价格')).toHaveValue('4.123');
  expect(screen.getByLabelText('监控标的')).toHaveValue('TEST:510300');
  expect(view.container.querySelectorAll('.monitor-event')).toHaveLength(0);
  expect(screen.queryByText('4.012')).not.toBeInTheDocument();
  expect(screen.queryByText('当前有效')).not.toBeInTheDocument();
  expect(screen.getByText('等待服务确认，不作为零条')).toBeInTheDocument();
});

it('withdraws current candidate meaning at its original 180-second deadline without waiting for a GET', async () => {
  vi.useFakeTimers();
  const value = sampledMonitorFixture(Date.now(), 174_000);
  const original = JSON.stringify(value);
  const fetcher = vi.fn(async () => json(value));
  vi.stubGlobal('fetch', fetcher);
  const view = render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await act(async () => {});
  expect(screen.getByText('当前有效')).toBeInTheDocument();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1_001);
  });
  expect(screen.queryByText('当前有效')).not.toBeInTheDocument();
  expect(screen.getByText('已过期')).toBeInTheDocument();
  expect(view.container.querySelector('.monitor-event')).toHaveAttribute('data-active', 'false');
  expect(screen.getByText('4.012')).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(JSON.stringify(value)).toBe(original);
});

it('shows three recent records before expansion and never replaces original evidence with the current rule', async () => {
  const value = monitorDemo();
  value.rules[0].version = 2;
  value.rules[0].enabled = false;
  value.alerts = Array.from({ length: 5 }, (_, index) => ({
    ...value.alerts[0],
    id: String(index + 1).repeat(64),
    threshold: '3.900',
  }));
  value.has_more_alerts = true;
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(value)),
  );
  const view = render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('4.012');
  expect(view.container.querySelectorAll('.monitor-event')).toHaveLength(3);
  fireEvent.click(screen.getByRole('button', { name: '显示更多记录（2）' }));
  expect(view.container.querySelectorAll('.monitor-event')).toHaveLength(5);
  const evidence = view.container.querySelector('.monitor-evidence')!;
  fireEvent.click(within(evidence as HTMLElement).getByText('查看依据'));
  expect(evidence).toHaveTextContent('上穿 3.900 · 版本 1');
  expect(evidence).toHaveTextContent('上一样本价格尚未提供');
  expect(evidence).not.toHaveTextContent('上穿 4.000 · 版本 2');
  expect(screen.getByText(/更早的提示未在本页展示/)).toBeInTheDocument();
});

it('retains a reading event while newer records arrive without retaining current validity', async () => {
  const value = monitorDemo();
  let current = value;
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(current)),
  );
  const view = render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('4.012');
  await act(async () => {
    fireEvent.click(screen.getByText('查看依据'));
  });
  current = { ...value, alerts: [{ ...value.alerts[0], id: 'd'.repeat(64) }, ...value.alerts] };
  fireEvent.click(screen.getByRole('button', { name: '刷新监控' }));
  await screen.findByText('已有新记录，关闭已展开的依据后更新列表。');
  expect(view.container.querySelectorAll('.monitor-event')).toHaveLength(1);
  expect(view.container.querySelector('.monitor-event')).toHaveAttribute(
    'data-alert-id',
    value.alerts[0].id,
  );
  await act(async () => {
    fireEvent.click(screen.getByText('查看依据'));
  });
  expect(view.container.querySelectorAll('.monitor-event')).toHaveLength(2);
});

it('reads the current payload for a held ID and withdraws it immediately when that ID leaves the admitted response', async () => {
  const value = sampledMonitorFixture();
  let current = value;
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(current)),
  );
  const view = render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('4.012');
  await act(async () => {
    fireEvent.click(screen.getByText('查看依据'));
  });
  expect(screen.getByText('当前有效')).toBeInTheDocument();
  current = {
    ...value,
    rules: value.rules.map((rule) => ({ ...rule, version: 2, enabled: false })),
    alerts: value.alerts.map((alert) => ({ ...alert, active: false })),
  };
  fireEvent.click(screen.getByRole('button', { name: '刷新监控' }));
  await screen.findByText('历史记录');
  expect(screen.queryByText('当前有效')).not.toBeInTheDocument();
  expect(view.container.querySelector('.monitor-evidence')).toHaveTextContent('版本 1');
  current = { ...current, alerts: [] };
  fireEvent.click(screen.getByRole('button', { name: '刷新监控' }));
  await screen.findByText('所读记录未在本次结果中确认，原正文已撤下。');
  expect(view.container.querySelectorAll('.monitor-event')).toHaveLength(0);
  expect(screen.queryByText('上一样本价格尚未提供，不使用昨收代替。')).not.toBeInTheDocument();
});

it('keeps the original unknown command, parameters and draft until explicit original-key verification or retry', async () => {
  const value = monitorDemo();
  const posts: Record<string, string>[] = [];
  const fetcher = vi.fn<typeof fetch>(async (url, init) => {
    if (init?.method === 'POST') {
      const body = JSON.parse(String(init.body));
      posts.push(body);
      if (posts.length === 1) throw new TypeError('TEST unconfirmed response');
      return json({
        contract: 'intraday-command/v1',
        request_id: body.request_id,
        status: 'confirmed',
        rule: {
          ...value.rules[0],
          ...body,
          id: crypto.randomUUID(),
          request_id: undefined,
          version: 1,
          enabled: true,
          created_at: value.checked_at,
          updated_at: value.checked_at,
        },
      });
    }
    if (String(url).includes('/commands/')) return json({ detail: { code: 'NOT_FOUND' } }, 404);
    return json(value);
  });
  vi.stubGlobal('fetch', fetcher);
  render(<MonitorWorkspace mode="real" onBrowseMarket={vi.fn()} />);
  await screen.findByText('4.012');
  fireEvent.click(screen.getByRole('button', { name: '设置价格条件' }));
  fireEvent.change(screen.getByLabelText('目标价格'), { target: { value: '4.123' } });
  fireEvent.click(screen.getByRole('button', { name: '添加价格条件' }));
  await screen.findByText(/尚未取得本次操作的确认/);
  const original = structuredClone(monitorCommands.getSnapshot().command);
  expect(screen.getByLabelText('目标价格')).toHaveValue('4.123');
  expect(screen.getByLabelText('监控标的')).toBeDisabled();
  expect(screen.getByRole('button', { name: '设置示例股票 · 演示条件' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '添加价格条件' }));
  expect(posts).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '收起设置' }));
  expect(screen.getByText(`原请求：${original?.request_id}`)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '核对原请求' }));
  await screen.findByRole('button', { name: '用原请求重试' });
  expect(monitorCommands.getSnapshot().command).toEqual(original);
  expect(posts).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '用原请求重试' }));
  await screen.findByText('规则已确认，正在重读当前监控。');
  expect(posts).toHaveLength(2);
  expect(posts[1]).toEqual(posts[0]);
  expect(monitorCommands.getSnapshot().command).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '设置价格条件' }));
  expect(screen.getByLabelText('目标价格')).toHaveValue('');
});
