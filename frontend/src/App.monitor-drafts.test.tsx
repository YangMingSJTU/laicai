import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { App } from './App';
import { monitorCommands } from './monitor/monitor-command';
import { monitorDemo } from './monitor/monitor-demo';

// Keep the real App, keyed MonitorWorkspace, reader, editor and command store.
// Unrelated settings and market workspaces do not participate in these TEST-only reads.
vi.mock('./market/CatalogWatchlist', () => ({ CatalogWatchlist: () => null }));
vi.mock('./market/PriceChart', () => ({ default: () => null }));
vi.mock('./platform/SystemAlerts', () => ({ SystemAlerts: () => null }));
vi.mock('./platform/ApiRuntimeStatus', () => ({ ApiRuntimeStatus: () => null }));
vi.mock('./platform/BackupScheduleStatus', () => ({ BackupScheduleStatus: () => null }));
vi.mock('./platform/AccessSessionControl', () => ({ AccessSessionControl: () => null }));
vi.mock('./platform/SecurityAuditHistory', () => ({ SecurityAuditHistory: () => null }));
vi.mock('./platform/OperationAuditPanel', () => ({ OperationAuditPanel: () => null }));
vi.mock('./platform/AccessAuditPanel', () => ({ AccessAuditPanel: () => null }));
vi.mock('./platform/HostJournalPanel', () => ({ HostJournalPanel: () => null }));

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
function realBranchFixture() {
  const value = monitorDemo();
  value.instruments[0].name = 'TEST 第一标的';
  value.instruments[1].name = 'TEST 第二标的';
  value.alerts = [];
  return value;
}
function mount() {
  window.history.replaceState(null, '', '/?page=monitor');
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <App />
    </QueryClientProvider>,
  );
}
function setDraft(price: string, side: string, direction: string) {
  fireEvent.change(screen.getByLabelText('目标价格'), { target: { value: price } });
  fireEvent.change(screen.getByLabelText('候选类型'), { target: { value: side } });
  fireEvent.change(screen.getByLabelText('触发方式'), { target: { value: direction } });
}
function expectDraft(price: string, side: string, direction: string) {
  expect(screen.getByLabelText('目标价格')).toHaveValue(price);
  expect(screen.getByLabelText('候选类型')).toHaveValue(side);
  expect(screen.getByLabelText('触发方式')).toHaveValue(direction);
}
function switchMode(mode: 'demo' | 'real') {
  fireEvent.change(screen.getByRole('combobox', { name: '数据模式' }), { target: { value: mode } });
}
beforeEach(() => sessionStorage.setItem('laicai.mode', '"real"'));
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('retains each instrument and mode draft across real App keyed unmounts without retaining quotes or submitting writes', async () => {
  const value = realBranchFixture();
  const fetcher = vi.fn<typeof fetch>(async (url) => {
    if (String(url) !== '/api/v1/monitor') throw new Error('Unexpected TEST read');
    return json(value);
  });
  const permission = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  vi.stubGlobal('Notification', { requestPermission: permission, permission: 'default' });
  mount();
  await screen.findByRole('button', { name: '设置TEST 第一标的条件' });
  const originalWorkspace = screen
    .getByRole('heading', { name: '盯盘' })
    .closest('.monitor-workspace');
  fireEvent.click(screen.getByRole('button', { name: '设置TEST 第一标的条件' }));
  setDraft('4.111', 'sell', 'cross_above');
  fireEvent.click(screen.getByRole('button', { name: '设置TEST 第二标的条件' }));
  setDraft('1400.00', 'buy', 'cross_below');
  fireEvent.click(screen.getByRole('button', { name: '预览设置' }));
  switchMode('demo');
  await screen.findByText(/报价、标的与提醒均为合成数据/);
  expect(originalWorkspace).not.toBeInTheDocument();
  expect(screen.queryByText('TEST 第一标的')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '设置沪深300ETF · 演示条件' }));
  expectDraft('', 'buy', 'cross_above');
  setDraft('4.999', 'buy', 'cross_below');
  fireEvent.click(screen.getByRole('button', { name: '设置示例股票 · 演示条件' }));
  setDraft('1600.00', 'sell', 'cross_above');
  const demoWorkspace = screen.getByRole('heading', { name: '盯盘' }).closest('.monitor-workspace');
  switchMode('real');
  await screen.findByRole('button', { name: '设置TEST 第一标的条件' });
  expect(demoWorkspace).not.toBeInTheDocument();
  expect(screen.queryByText(/报价、标的与提醒均为合成数据/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '设置TEST 第一标的条件' }));
  expectDraft('4.111', 'sell', 'cross_above');
  fireEvent.click(screen.getByRole('button', { name: '设置TEST 第二标的条件' }));
  expectDraft('1400.00', 'buy', 'cross_below');
  switchMode('demo');
  await screen.findByText(/报价、标的与提醒均为合成数据/);
  fireEvent.click(screen.getByRole('button', { name: '设置沪深300ETF · 演示条件' }));
  expectDraft('4.999', 'buy', 'cross_below');
  fireEvent.click(screen.getByRole('button', { name: '设置示例股票 · 演示条件' }));
  expectDraft('1600.00', 'sell', 'cross_above');
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(fetcher.mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(true);
  expect(permission).not.toHaveBeenCalled();
});

it('retains an unknown original request across App modes and retries only its original identity after explicit verification', async () => {
  let value = realBranchFixture();
  const posts: Record<string, string>[] = [];
  const commandReads: string[] = [];
  const fetcher = vi.fn<typeof fetch>(async (url, init) => {
    if (String(url) === '/api/v1/monitor/rules' && init?.method === 'POST') {
      const body = JSON.parse(String(init.body)) as Record<string, string>;
      posts.push(body);
      if (posts.length === 1) throw new TypeError('TEST unknown response');
      const rule = {
        ...value.rules[0],
        id: '00000000-0000-4000-8000-000000000099',
        instrument_id: body.instrument_id,
        side: body.side as 'sell',
        direction: body.direction as 'cross_below',
        threshold: body.threshold,
      };
      value = { ...value, checked_at: new Date().toISOString(), rules: [...value.rules, rule] };
      return json({
        contract: 'intraday-command/v1',
        request_id: body.request_id,
        status: 'confirmed',
        rule,
      });
    }
    if (String(url).startsWith('/api/v1/monitor/commands/')) {
      commandReads.push(String(url));
      return json({ detail: { code: 'NOT_FOUND' } }, 404);
    }
    if (String(url) === '/api/v1/monitor') return json(value);
    throw new Error('Unexpected TEST request');
  });
  vi.stubGlobal('fetch', fetcher);
  mount();
  await screen.findByRole('button', { name: '设置TEST 第一标的条件' });
  fireEvent.click(screen.getByRole('button', { name: '设置TEST 第一标的条件' }));
  setDraft('4.222', 'sell', 'cross_below');
  fireEvent.click(screen.getByRole('button', { name: '添加价格条件' }));
  await screen.findByText(/尚未取得本次操作的确认/);
  const original = structuredClone(monitorCommands.getSnapshot().command);
  expect(original?.kind).toBe('create');
  expect(posts).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '预览设置' }));
  switchMode('demo');
  await screen.findByText(/报价、标的与提醒均为合成数据/);
  fireEvent.click(screen.getByRole('button', { name: '设置沪深300ETF · 演示条件' }));
  setDraft('4.888', 'buy', 'cross_above');
  expect(posts).toHaveLength(1);
  expect(monitorCommands.getSnapshot().command).toEqual(original);
  switchMode('real');
  await screen.findByRole('button', { name: '设置TEST 第一标的条件' });
  expect(screen.getByText('原请求：' + original?.request_id)).toBeVisible();
  expect(screen.getByRole('button', { name: '设置TEST 第一标的条件' })).toBeDisabled();
  expect(JSON.parse(sessionStorage.getItem('laicai.monitor.pending-command.v1')!)).toEqual(
    original,
  );
  expect(posts).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '核对原请求' }));
  await screen.findByRole('button', { name: '用原请求重试' });
  expect(commandReads).toEqual(['/api/v1/monitor/commands/' + original?.request_id]);
  expect(monitorCommands.getSnapshot().command).toEqual(original);
  expect(posts).toHaveLength(1);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: '用原请求重试' }));
  });
  await screen.findByText('规则已确认，正在重读当前监控。');
  expect(posts).toHaveLength(2);
  expect(posts[1]).toEqual(posts[0]);
  expect(monitorCommands.getSnapshot().command).toBeNull();
  switchMode('demo');
  await screen.findByText(/报价、标的与提醒均为合成数据/);
  fireEvent.click(screen.getByRole('button', { name: '设置沪深300ETF · 演示条件' }));
  expectDraft('4.888', 'buy', 'cross_above');
});
