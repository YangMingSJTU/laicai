import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BacktestPanel } from './BacktestPanel';
import { createBacktestTestService } from './backtest.test-support';
import type { DatasetBasis } from './backtest-api';

vi.mock('./BacktestChart', () => ({ default: () => <div role="img" aria-label="历史回测净值" /> }));
afterEach(() => vi.unstubAllGlobals());
function setup(service = createBacktestTestService()) {
  vi.stubGlobal('fetch', service.fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <BacktestPanel releases={[service.release]} />
    </QueryClientProvider>,
  );
  return { ...service, client };
}
// Synthetic HTTP responses exercise real-mode presentation, not data approval or live returns.
function syntheticRealModeService() {
  const service = createBacktestTestService();
  const instrumentId = 'XSHG:510300';
  service.release.config.instrument_ids = [instrumentId];
  service.dataset.instrument_id = instrumentId;
  service.dataset.data_mode = 'real';
  service.dataset.label = '合成 HTTP 响应 · 真实模式边界';
  service.run.instrument_id = instrumentId;
  service.run.data_mode = 'real';
  service.state.runs.forEach((run) => {
    run.instrument_id = instrumentId;
    run.data_mode = 'real';
  });
  service.report.data_mode = 'real';
  service.report.result.data_mode = 'real';
  service.report.result.manifest.input.instrument_id = instrumentId;
  for (const rows of [
    service.report.result.strategy_trades,
    service.report.result.benchmark_trades,
    service.report.result.strategy_positions,
    service.report.result.benchmark_positions,
  ])
    rows.forEach((row) => {
      row.instrument_id = instrumentId;
    });
  return service;
}
function syntheticBasis(): DatasetBasis {
  return {
    label: '合成 HTTP 响应 · 冻结报告依据',
    price_basis: 'unadjusted',
    bar_count: 25,
    captured_from: '2026-10-11T08:00:00.123456Z',
    captured_through: '2026-10-11T08:00:00.124456Z',
    unknown_publication_count: 25,
    source_refs: ['https://www.baostock.com/mainContent?file=api.html', 'docs/source-review.md'],
    execution_model: 'daily_open_proxy',
  };
}
describe('same-page historical backtests', () => {
  it('binds acknowledgement to the frozen dataset even when a background refresh replaces it', async () => {
    const service = setup(createBacktestTestService(false));
    const user = userEvent.setup();
    const create = await screen.findByRole('button', { name: '创建历史回测' });
    const accept = screen.getByLabelText('我理解这是历史回测，不是前瞻模拟或真实交易。');
    await user.click(accept);
    expect(create).toBeEnabled();
    const replacement = { ...service.dataset, id: 'd'.repeat(64), label: '另一份冻结执行数据' };
    service.state.datasets = [replacement];
    await act(async () => {
      await service.client.invalidateQueries({ queryKey: ['historical-backtest', 'datasets'] });
    });
    await waitFor(() => expect(screen.getByLabelText('回测数据集')).toHaveValue(replacement.id));
    expect(accept).not.toBeChecked();
    expect(create).toBeDisabled();
    expect(service.state.writes).toBe(0);
    await user.click(accept);
    await user.click(create);
    await waitFor(() => expect(service.state.writes).toBe(1));
    expect(service.calls.find((call) => call.method === 'POST')?.body.dataset_id).toBe(
      replacement.id,
    );
  });
  it('shows frozen execution assumptions before creating a run and blocks mismatched decision timing', async () => {
    const service = createBacktestTestService(false);
    service.dataset.decision_delay_minutes = 180;
    setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByText('查看本次回测的执行假设'));
    expect(screen.getByText('0.0001 / 0.0001')).toBeVisible();
    expect(screen.getByText('数据集 180 分钟 / 发布版本 30 分钟')).toBeVisible();
    expect(screen.getByText(/当前发布版本收盘后 30 分钟决策，此数据集要求 180 分钟/)).toBeVisible();
    expect(screen.getByText(/复制\/新建草稿、调整延迟后校验并发布新版本/)).toBeVisible();
    expect(screen.getByText(/开盘前 15 分钟/)).toBeVisible();
    expect(screen.getByText(/覆盖完整/)).toBeVisible();
    expect(screen.getByText('单笔申报上限')).toBeVisible();
    expect(screen.getByText('未指定')).toBeVisible();
    await user.click(screen.getByLabelText('我理解这是历史回测，不是前瞻模拟或真实交易。'));
    expect(screen.getByRole('button', { name: '创建历史回测' })).toBeDisabled();
    expect(service.state.writes).toBe(0);
    expect(service.release.config.timing.delay_minutes).toBe(30);
  });
  it('does not offer a pretend run when execution evidence has not been approved', async () => {
    setup(createBacktestTestService(false, false));
    expect(
      await screen.findByRole('heading', { name: '尚未登记可用执行数据，暂不能创建回测' }),
    ).toBeVisible();
    expect(screen.queryByRole('button', { name: '创建历史回测' })).not.toBeInTheDocument();
    expect(await screen.findByText('此版本还没有历史回测任务。')).toBeVisible();
  });
  it('creates an explicitly acknowledged historical task with decimal-string cash and cancels it', async () => {
    const service = setup(createBacktestTestService(false));
    const user = userEvent.setup();
    expect(await screen.findByRole('button', { name: '创建历史回测' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('回测初始资金'), { target: { value: '12345.67' } });
    await user.click(screen.getByLabelText('我理解这是历史回测，不是前瞻模拟或真实交易。'));
    await user.click(screen.getByRole('button', { name: '创建历史回测' }));
    expect(await screen.findByText('排队中')).toBeVisible();
    expect(service.calls.find((call) => call.method === 'POST')?.body).toMatchObject({
      release_id: service.release.id,
      dataset_id: service.dataset.id,
      initial_cash: '12345.67',
    });
    await user.click(screen.getByRole('button', { name: '取消回测' }));
    expect(await screen.findByText('已取消')).toBeVisible();
    expect(service.state.runs[0].status).toBe('cancelled');
  });
  it('shows labelled synthetic net values and appends twenty-at-a-time evidence without changing the report', async () => {
    const service = setup();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '查看回测报告' }));
    expect(await screen.findByRole('region', { name: '历史回测报告' })).toBeVisible();
    expect(await screen.findByRole('img', { name: '历史回测净值' })).toBeVisible();
    expect(screen.getAllByText('合成夹具回测 · 非真实收益')).toHaveLength(2);
    expect(screen.getByText('12.00%')).toBeVisible();
    expect(screen.getByText('9.60%')).toBeVisible();
    await user.click(screen.getByText(/策略成交与成本/, { selector: 'summary' }));
    const table = screen.getByRole('table', { name: '策略成交与成本' });
    expect(table.querySelectorAll('tbody tr')).toHaveLength(20);
    await user.click(screen.getByRole('button', { name: '再展开 20 条策略成交与成本' }));
    expect(table.querySelectorAll('tbody tr')).toHaveLength(25);
    expect(service.calls.filter((call) => call.path.includes('/reports/'))).toHaveLength(1);
  });
  it('never displays another release report and retries only the report block', async () => {
    const service = setup();
    const user = userEvent.setup();
    const original = structuredClone(service.state.report);
    service.state.report.release_id = 'foreign-release';
    await user.click(await screen.findByRole('button', { name: '查看回测报告' }));
    expect(await screen.findByRole('heading', { name: '固定报告读取未通过' })).toBeVisible();
    expect(screen.queryByRole('img', { name: '历史回测净值' })).not.toBeInTheDocument();
    service.state.report = original;
    await user.click(screen.getByRole('button', { name: '重试此区块' }));
    expect(await screen.findByRole('img', { name: '历史回测净值' })).toBeVisible();
  });
  it('preserves incomplete values as unavailable and visibly marks restricted research', async () => {
    const service = createBacktestTestService();
    service.state.report.result.status = 'incomplete';
    service.state.report.result.strategy_metrics = {
      ...service.state.report.result.strategy_metrics,
      complete: false,
      nav: null,
      interval_return: null,
      maximum_drawdown: null,
    };
    setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '查看回测报告' }));
    expect(await screen.findByText('估值不完整')).toBeVisible();
    expect(await screen.findByRole('heading', { name: '研究结果有限制' })).toBeVisible();
    await waitFor(() => expect(screen.getAllByText('—').length).toBeGreaterThan(0));
    expect(screen.queryByText('12.00%')).not.toBeInTheDocument();
  });
  it('keeps real assumed-availability boundaries and compact costs visible without opening details', async () => {
    const synthetic = syntheticRealModeService();
    synthetic.dataset.rules.max_order_quantity = '1000000';
    const service = setup(synthetic);
    const user = userEvent.setup();
    await screen.findByRole('button', { name: '创建历史回测' });
    expect(screen.getAllByText('真实价格 · 受限历史研究')).toHaveLength(2);
    expect(screen.getByText(/实际接收时间不能回填为历史可用时间/)).toBeVisible();
    expect(screen.getByText(/不授予正式预测或前瞻模拟权限/)).toBeVisible();
    const costs = screen.getByLabelText('冻结成本摘要');
    expect(within(costs).getByText('0.01% / 0.01%')).toBeVisible();
    expect(within(costs).getByText('0.00 bps')).toBeVisible();
    expect(within(costs).getByText('10%')).toBeVisible();
    expect(screen.getByText('冻结数据集')).not.toBeVisible();
    await user.click(screen.getByRole('button', { name: '查看回测报告' }));
    expect(await screen.findByRole('region', { name: '历史回测报告' })).toBeVisible();
    expect(screen.getAllByText('真实价格 · 受限历史研究')).toHaveLength(3);
    expect(screen.getAllByLabelText('冻结成本摘要')).toHaveLength(2);
    expect(screen.getByText('冻结执行规则')).not.toBeVisible();
    await user.click(screen.getByText('数据、成本与可复现清单', { selector: 'summary' }));
    expect(screen.getByText('冻结执行规则')).toBeVisible();
    const report = screen.getByRole('region', { name: '历史回测报告' });
    expect(within(report).getByText('单笔申报上限')).toBeVisible();
    expect(within(report).getByText('1000000')).toBeVisible();
    expect(service.state.writes).toBe(0);
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
  });
  it('labels a real strict report limited from its frozen quality, not from the current dataset', async () => {
    const service = syntheticRealModeService();
    service.dataset.availability_policy = 'strict';
    service.report.result.manifest.input.availability_policy = 'strict';
    setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '查看回测报告' }));
    expect(await screen.findByText('真实价格 · 受限历史研究')).toBeVisible();
    expect(screen.getAllByText('真实价格 · 历史回测')).toHaveLength(2);
    expect(screen.queryByText(/本实验采用收盘后可用性假设/)).not.toBeInTheDocument();
  });
  it('does not infer limited task quality when its dataset is unavailable, but preserves the frozen report boundary', async () => {
    const service = syntheticRealModeService();
    service.state.datasets = [];
    setup(service);
    const user = userEvent.setup();
    await screen.findByRole('button', { name: '查看回测报告' });
    expect(screen.getByText('真实价格 · 历史回测')).toBeVisible();
    expect(screen.queryByText('真实价格 · 受限历史研究')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '查看回测报告' }));
    expect(await screen.findByText('真实价格 · 受限历史研究')).toBeVisible();
    expect(screen.getByRole('button', { name: '导出衍生报告 JSON' })).toBeEnabled();
    expect(screen.getByText(/点击后核验本次许可并下载/)).toBeVisible();
    expect(service.state.writes).toBe(0);
  });
  it('keeps frozen report provenance interpretable after its dataset is withdrawn, with safe same-page references', async () => {
    const service = syntheticRealModeService();
    const basis = syntheticBasis();
    service.report.dataset_basis = basis;
    service.state.datasets = [];
    setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '查看回测报告' }));
    const report = await screen.findByRole('region', { name: '历史回测报告' });
    await user.click(within(report).getByText('数据、成本与可复现清单', { selector: 'summary' }));
    expect(within(report).getByText(basis.label)).toBeVisible();
    expect(within(report).getByText('未复权价格')).toBeVisible();
    expect(within(report).getByText(basis.captured_from!)).toBeVisible();
    expect(within(report).getByText(basis.captured_through!)).toBeVisible();
    expect(within(report).getByText('25 / 25 条')).toBeVisible();
    expect(within(report).getByText(/日线开盘价仅是假设执行代理，不是逐笔成交证明/)).toBeVisible();
    const official = within(report).getByRole('link', { name: basis.source_refs[0] });
    expect(official).toHaveAttribute('href', basis.source_refs[0]);
    expect(official).toHaveAttribute('rel', 'noopener noreferrer');
    expect(within(report).getByText(basis.source_refs[1])).toBeVisible();
    expect(
      within(report).queryByRole('link', { name: basis.source_refs[1] }),
    ).not.toBeInTheDocument();
    expect(within(report).getByRole('button', { name: '导出衍生报告 JSON' })).toBeEnabled();
    expect(within(report).getByText(/点击后核验本次许可并下载/)).toBeVisible();
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
  });
  it('does not borrow current catalog provenance for a historical report with no frozen basis', async () => {
    const service = syntheticRealModeService();
    service.dataset.basis = { ...syntheticBasis(), label: '当前目录依据，不能替代旧报告' };
    service.report.dataset_basis = null;
    setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByText('查看本次回测的执行假设'));
    expect(screen.getByText('当前目录依据，不能替代旧报告')).toBeVisible();
    await user.click(screen.getByRole('button', { name: '查看回测报告' }));
    const report = await screen.findByRole('region', { name: '历史回测报告' });
    await user.click(within(report).getByText('数据、成本与可复现清单', { selector: 'summary' }));
    expect(within(report).getByText(/此记录未保存完整数据依据/)).toBeVisible();
    expect(within(report).queryByText('当前目录依据，不能替代旧报告')).not.toBeInTheDocument();
    expect(within(report).queryByRole('link')).not.toBeInTheDocument();
  });
});
