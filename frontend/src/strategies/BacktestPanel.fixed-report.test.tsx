import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BacktestPanel } from './BacktestPanel';
import { StrategyWorkspace } from './StrategyWorkspace';
import { createBacktestTestService } from './backtest.test-support';
import { parseStrategyTarget } from './strategy-links';

vi.mock('./BacktestChart', () => ({ default: () => <div role="img" aria-label="历史回测净值" /> }));
const clients: QueryClient[] = [];
afterEach(() => {
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/');
});
function setup(service = createBacktestTestService()) {
  window.history.replaceState({}, '', '/?page=strategies');
  vi.stubGlobal('fetch', service.fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const tree = (canOpenReport = true) => (
    <QueryClientProvider client={client}>
      <BacktestPanel releases={[service.release]} canOpenReport={canOpenReport} />
    </QueryClientProvider>
  );
  const view = render(tree());
  return {
    ...service,
    client,
    view,
    linkAllowed: (allowed: boolean) => view.rerender(tree(allowed)),
  };
}
async function open() {
  fireEvent.click(await screen.findByRole('button', { name: '查看回测报告' }));
}

describe('workspace reports use the same exact-release reader as fixed destinations', () => {
  it.each(['run', 'report'])(
    'contains a malformed legacy directory %s identity without crashing the editor or reading a report',
    async (field) => {
      const service = createBacktestTestService();
      if (field === 'run') service.state.runs[0].id = 'not-a-uuid';
      else service.state.runs[0].report_id = 'not-a-report-hash';
      setup(service);
      await open();
      await screen.findByRole('heading', { name: '固定报告读取未通过' });
      expect(screen.queryByRole('link', { name: '报告直链' })).toBeNull();
      expect(
        service.calls.some((call) => /\/reports\/|\/releases\/[^/]+\/backtests\//.test(call.path)),
      ).toBe(false);
      expect(screen.getByRole('combobox', { name: '回测发布版本' })).toBeVisible();
    },
  );
  it('does not read before selection, then supplies a reloadable exact tuple without changing this URL', async () => {
    const service = setup();
    await screen.findByRole('button', { name: '查看回测报告' });
    expect(
      service.calls.some((call) => /\/reports\/|\/releases\/[^/]+\/backtests\//.test(call.path)),
    ).toBe(false);
    const href = window.location.href;
    await open();
    await screen.findByRole('img', { name: '历史回测净值' });
    const link = screen.getByRole('link', { name: '报告直链' });
    const destination = new URL(link.getAttribute('href')!, href);
    expect(parseStrategyTarget(destination.search)).toEqual({
      kind: 'release',
      releaseId: service.release.id,
      scope: 'fixture',
      instrumentId: service.release.config.instrument_ids[0],
      report: { runId: service.run.id, reportId: service.report.id },
    });
    // App's exact-report URL protocol owns entry restoration; a cold fragment
    // would hand scrolling back to the browser before the lazy result is ready.
    expect(destination.hash).toBe('');
    expect(window.location.href).toBe(href);
    expect(
      service.calls.filter((call) => call.path.endsWith('/backtests/' + service.run.id)),
    ).toHaveLength(1);
    expect(
      service.calls.filter((call) => call.path.endsWith('/reports/' + service.report.id)),
    ).toHaveLength(1);
    expect(service.state.writes).toBe(0);
  });

  it('retains the original report when it falls out of the latest task directory', async () => {
    const service = setup();
    await open();
    const chart = await screen.findByRole('img', { name: '历史回测净值' });
    const link = screen.getByRole('link', { name: '报告直链' }).getAttribute('href');
    service.state.runs = [];
    await act(() =>
      service.client.invalidateQueries({ queryKey: ['historical-backtest', 'runs'] }),
    );
    await screen.findByText('此版本还没有历史回测任务。');
    expect(screen.getByRole('img', { name: '历史回测净值' })).toBe(chart);
    expect(screen.getByRole('link', { name: '报告直链' })).toHaveAttribute('href', link);
    expect(
      service.calls.filter((call) => call.path.endsWith('/reports/' + service.report.id)),
    ).toHaveLength(1);
  });

  it.each(['code', 'parameters', 'risk', 'delay'])(
    'rejects a report whose frozen %s belongs to another configuration',
    async (field) => {
      const service = createBacktestTestService();
      const input = service.report.result.manifest.input;
      const strategy = input.strategy as Record<string, unknown>;
      if (field === 'code') strategy.code_hash = 'f'.repeat(64);
      else if (field === 'parameters')
        strategy.parameters = [
          ['fast_period', 10],
          ['slow_period', 20],
        ];
      else if (field === 'risk') strategy.max_position_weight = '0.8';
      else input.decision_delay_minutes = 180;
      setup(service);
      await open();
      await screen.findByRole('heading', { name: '固定报告读取未通过' });
      expect(screen.queryByRole('img', { name: '历史回测净值' })).toBeNull();
      expect(screen.queryByText('12.00%')).toBeNull();
      expect(service.state.writes).toBe(0);
    },
  );

  it('suppresses departure links while the parent retains a dirty or busy editor without cancelling the report', async () => {
    const service = setup();
    await open();
    const chart = await screen.findByRole('img', { name: '历史回测净值' });
    service.linkAllowed(false);
    expect(screen.queryByRole('link', { name: '报告直链' })).toBeNull();
    expect(screen.getByText(/先保存草稿，或完成并核对当前操作/)).toBeVisible();
    expect(screen.getByRole('img', { name: '历史回测净值' })).toBe(chart);
    service.linkAllowed(true);
    await screen.findByRole('link', { name: '报告直链' });
    expect(
      service.calls.filter((call) => call.path.endsWith('/reports/' + service.report.id)),
    ).toHaveLength(1);
  });

  it('reads a fresh original reference on explicit reopen and rejects a withdrawn task before reading a report', async () => {
    const service = setup();
    await open();
    await screen.findByRole('img', { name: '历史回测净值' });
    fireEvent.click(screen.getByRole('button', { name: '收起固定报告' }));
    await waitFor(() => expect(screen.queryByRole('img', { name: '历史回测净值' })).toBeNull());
    const original = service.fetch;
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes('/backtests/' + service.run.id))
        return Promise.resolve(new Response('{"detail":{"code":"NOT_FOUND"}}', { status: 404 }));
      return original(input, init);
    });
    await open();
    await screen.findByRole('heading', { name: '固定报告读取未通过' });
    expect(screen.queryByRole('img', { name: '历史回测净值' })).toBeNull();
    expect(
      service.calls.filter((call) => call.path.endsWith('/reports/' + service.report.id)),
    ).toHaveLength(1);
  });

  it('keeps the report readable but suppresses links during an outstanding or unknown run submission', async () => {
    const service = setup();
    await open();
    const chart = await screen.findByRole('img', { name: '历史回测净值' });
    expect(screen.getByRole('link', { name: '报告直链' })).toBeVisible();
    let reject!: (reason: unknown) => void;
    const pending = new Promise<Response>((_resolve, no) => {
      reject = no;
    });
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith('/backtests/runs') && init?.method === 'POST') return pending;
      return service.fetch(input, init);
    });
    fireEvent.click(screen.getByLabelText('我理解这是历史回测，不是前瞻模拟或真实交易。'));
    fireEvent.click(screen.getByRole('button', { name: '创建历史回测' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '创建历史回测' })).toBeDisabled(),
    );
    expect(screen.queryByRole('link', { name: '报告直链' })).toBeNull();
    expect(screen.getByRole('img', { name: '历史回测净值' })).toBe(chart);
    await act(async () => {
      reject(new Error('UNKNOWN_TRANSPORT_OUTCOME'));
    });
    await screen.findByRole('heading', { name: '回测操作未完成' });
    expect(screen.queryByRole('link', { name: '报告直链' })).toBeNull();
    expect(screen.getByRole('img', { name: '历史回测净值' })).toBe(chart);
  });

  it('does not clear an unknown create key when cancelling another run, or replace it after input changes', async () => {
    const original = createBacktestTestService();
    original.state.runs.unshift({
      ...original.run,
      id: '20000000-0000-4000-8000-000000000002',
      status: 'queued',
      report_id: null,
    });
    const service = setup(original);
    await open();
    await screen.findByRole('img', { name: '历史回测净值' });
    const submitted: string[] = [];
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith('/backtests/runs') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as {
          idempotency_key: string;
          dataset_id: string;
          initial_cash: string;
        };
        submitted.push(body.idempotency_key);
        if (submitted.length === 1) return Promise.reject(new Error('UNKNOWN_TRANSPORT_OUTCOME'));
        const created = {
          ...service.run,
          id: '20000000-0000-4000-8000-000000000003',
          status: 'queued' as const,
          report_id: null,
          dataset_id: body.dataset_id,
          initial_cash: body.initial_cash,
        };
        service.state.runs.unshift(created);
        return Promise.resolve(
          new Response(JSON.stringify(created), {
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return service.fetch(input, init);
    });
    fireEvent.click(screen.getByLabelText('我理解这是历史回测，不是前瞻模拟或真实交易。'));
    fireEvent.click(screen.getByRole('button', { name: '创建历史回测' }));
    await screen.findByRole('heading', { name: '回测操作未完成' });
    fireEvent.click(screen.getByRole('button', { name: '取消回测' }));
    await screen.findByText('已取消');
    expect(screen.queryByRole('link', { name: '报告直链' })).toBeNull();
    expect(screen.getByText(/原创建请求结果尚未确认/)).toBeVisible();
    fireEvent.change(screen.getByLabelText('回测初始资金'), { target: { value: '200000' } });
    fireEvent.click(screen.getByLabelText('我理解这是历史回测，不是前瞻模拟或真实交易。'));
    expect(screen.getByRole('button', { name: '创建历史回测' })).toBeDisabled();
    expect(submitted).toHaveLength(1);
    fireEvent.change(screen.getByLabelText('回测初始资金'), { target: { value: '100000' } });
    fireEvent.click(screen.getByLabelText('我理解这是历史回测，不是前瞻模拟或真实交易。'));
    fireEvent.click(screen.getByRole('button', { name: '创建历史回测' }));
    await waitFor(() => expect(submitted).toHaveLength(2));
    expect(submitted[1]).toBe(submitted[0]);
  });

  it('receives dirty-editor departure protection from the actual workspace while same-page reading stays mounted', async () => {
    const service = createBacktestTestService();
    vi.stubGlobal('fetch', service.fetch);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    clients.push(client);
    render(
      <QueryClientProvider client={client}>
        <StrategyWorkspace />
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: /^合成历史研究/ }));
    await open();
    const chart = await screen.findByRole('img', { name: '历史回测净值' });
    await screen.findByRole('link', { name: '报告直链' });
    fireEvent.change(screen.getByLabelText('策略名称'), { target: { value: '保留本地研究草稿' } });
    expect(screen.queryByRole('link', { name: '报告直链' })).toBeNull();
    expect(screen.getByRole('img', { name: '历史回测净值' })).toBe(chart);
    expect(service.strategies.state.writes).toBe(0);
  });
});
